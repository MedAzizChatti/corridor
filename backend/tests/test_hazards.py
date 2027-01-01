from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from geoalchemy2 import Geography
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy import and_, cast, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.main import app
from app.models import Company, Hazard, Route, Shipment, SimState, Warehouse
from app.routers.sim import get_company_slug
from app.world.builder import build_world
from app.world.hazards import hazard_area
from app.world.routing import FakeRouter
from app.world.scenario import load_scenario
from app.world.weather import GridPoint, Recording, fetch_recording
from tests.factories import log_in, point, small_scenario

T0 = datetime(2012, 10, 29, 12, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)
SCENARIOS = Path(__file__).parents[1] / "scenarios"


def recording(rows: list[list[list[float]]]) -> Recording:
    """rows[y][x] = the gusts of one cell, hour by hour. 1 degree cells from (0, 0)."""
    return Recording(
        source="test",
        step_deg=1,
        start=T0,
        points=[
            GridPoint(lon=x, lat=y, gust_mps=gusts, rain_mm=[0.0] * len(gusts))
            for y, row in enumerate(rows)
            for x, gusts in enumerate(row)
        ],
    )


def test_neighbouring_cells_merge_and_separate_cells_stay_apart() -> None:
    grid = recording([[[30], [31], [0], [30]]])
    area = hazard_area(grid, "wind", 30, T0, T0 + HOUR)
    assert sorted(p.bounds for p in area.shape.geoms) == [
        (-0.5, -0.5, 1.5, 0.5),
        (2.5, -0.5, 3.5, 0.5),
    ]
    assert area.peak == 31


def test_threshold_is_inclusive() -> None:
    area = hazard_area(recording([[[29.9], [30.0]]]), "wind", 30, T0, T0 + HOUR)
    assert area.shape.bounds == (0.5, -0.5, 1.5, 0.5)


def test_only_the_hours_of_the_window_count() -> None:
    # Cell 0 is windy before the window, cell 1 during it, cell 2 at its end (excluded).
    grid = recording([[[40, 0, 0, 0], [0, 0, 40, 0], [0, 0, 0, 40]]])
    area = hazard_area(grid, "wind", 30, T0 + HOUR, T0 + 3 * HOUR)
    assert area.shape.bounds == (0.5, -0.5, 1.5, 0.5)


def test_a_hazard_that_covers_nothing_is_an_error() -> None:
    with pytest.raises(ValueError, match="no wind >= 99"):
        hazard_area(recording([[[1]]]), "wind", 99, T0, T0 + HOUR)


def test_hazard_must_end_after_it_is_issued() -> None:
    with pytest.raises(ValidationError, match="ends before"):
        small_scenario(
            hazards=[
                {
                    "code": "H",
                    "name": "x",
                    "kind": "wind",
                    "threshold": 1,
                    "issued_at": "2026-10-29T14:00:00Z",
                    "ends_at": "2026-10-29T13:00:00Z",
                    "recording": "sandy_2012.json",
                    "recorded_at": "2012-10-29T14:00:00Z",
                }
            ]
        )


async def test_open_meteo_batches_keep_points_and_values_together() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        # Answer each point with its own coordinates as weather, so a mix-up is visible.
        lons = request.url.params["longitude"].split(",")
        lats = request.url.params["latitude"].split(",")
        assert request.url.params["wind_speed_unit"] == "ms"
        assert len(lons) <= 100
        body = [
            {"hourly": {"wind_gusts_10m": [float(lon)], "precipitation": [float(lat)]}}
            for lon, lat in zip(lons, lats, strict=True)
        ]
        return httpx.Response(200, json=body if len(body) > 1 else body[0])

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    result = await fetch_recording(client, (0, 0, 25, 0), T0, T0)  # 101 points: batches of 100 + 1

    assert len(result.points) == 101
    assert all((p.gust_mps, p.rain_mm) == ([p.lon], [p.lat]) for p in result.points)


@pytest.fixture
async def us_east(client: AsyncClient, db_session: AsyncSession) -> AsyncClient:
    scenario = load_scenario(SCENARIOS / "us_east.yaml").model_copy(update={"slug": "test-us"})
    await build_world(db_session, scenario, FakeRouter())
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_company_slug] = lambda: "test-us"
    await log_in(client)
    return client


async def test_sandy_covers_newark_and_boston_but_not_philadelphia(
    us_east: AsyncClient, db_session: AsyncSession
) -> None:
    # The demo depends on this: trucks are rerouted TO Philadelphia.
    inside = await db_session.scalars(
        select(Warehouse.code)
        .join(Hazard, Hazard.company_id == Warehouse.company_id)
        .where(func.ST_Intersects(Hazard.geom, Warehouse.geom), Hazard.code == "SANDY-WIND")
    )
    assert set(inside) & {"WH-NWK", "WH-BOS", "WH-PHL", "WH-BAL", "WH-RIC"} == {"WH-NWK", "WH-BOS"}


@pytest.mark.parametrize(
    ("clock", "visible"),
    [("13:59", []), ("14:00", ["SANDY-WIND"]), ("18:59", ["SANDY-WIND"]), ("19:00", [])],
)
async def test_the_storm_appears_and_ends_at_its_scheduled_time(
    us_east: AsyncClient, db_session: AsyncSession, clock: str, visible: list[str]
) -> None:
    await db_session.execute(
        update(SimState).values(sim_time=datetime.fromisoformat(f"2026-10-29T{clock}+00:00"))
    )
    body = (await us_east.get("/api/hazards")).json()
    assert [f["properties"]["code"] for f in body["features"]] == visible
    assert all(f["geometry"]["type"] == "MultiPolygon" for f in body["features"])


@pytest.fixture
async def spain(db_session: AsyncSession) -> Company:
    scenario = load_scenario(SCENARIOS / "spain_valencia.yaml")
    return await build_world(
        db_session, scenario.model_copy(update={"slug": "test-spain"}), FakeRouter()
    )


async def test_dana_covers_valencia_and_requena_and_stays_far_from_the_safe_warehouses(
    spain: Company, db_session: AsyncSession
) -> None:
    # The demo depends on this: trucks are rerouted to a warehouse outside the flood.
    metres = func.ST_Distance(cast(Hazard.geom, Geography), cast(Warehouse.geom, Geography))
    rows = await db_session.execute(
        select(Warehouse.code, metres)
        .join(Hazard, Hazard.company_id == Warehouse.company_id)
        .where(Warehouse.company_id == spain.id, Hazard.code == "DANA-RAIN")
    )
    distance = {code: m for code, m in rows}
    assert {code for code, m in distance.items() if m == 0} == {"WH-VLC", "WH-REQ"}
    assert all(distance[code] > 25_000 for code in ("WH-ABC", "WH-ALC", "WH-ZAZ"))


async def test_dana_covers_the_towns_that_flooded(spain: Company, db_session: AsyncSession) -> None:
    # Chiva and Turis, inland of Valencia: the worst rain of the real event fell around them.
    towns = [point(-0.72, 39.47), point(-0.71, 39.39)]
    covered = await db_session.scalar(
        select(and_(*(func.ST_Intersects(Hazard.geom, town) for town in towns))).where(
            Hazard.company_id == spain.id, Hazard.code == "DANA-RAIN"
        )
    )
    assert covered is True


async def test_dana_blocks_some_trips_but_not_all(spain: Company, db_session: AsyncSession) -> None:
    crossing = await db_session.scalars(
        select(func.ST_Intersects(Route.geom, Hazard.geom))
        .select_from(Shipment)
        .join(Route, Route.id == Shipment.route_id)
        .join(Hazard, Hazard.company_id == Shipment.company_id)
        .where(Shipment.company_id == spain.id, Hazard.code == "DANA-RAIN")
    )
    assert set(crossing) == {True, False}
