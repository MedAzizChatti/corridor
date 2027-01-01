import json
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from geoalchemy2 import Geography
from httpx import AsyncClient
from sqlalchemy import cast, event, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.db import get_db
from app.main import app
from app.models import Company, Route, Shipment, SimState, Truck
from app.routers.sim import get_company_slug, position_events
from app.settings import get_settings
from app.sim.clock import SimClock
from app.sim.leader import step, try_lead
from app.world.builder import build_world
from app.world.routing import FakeRouter
from tests.factories import log_in, small_scenario

START = datetime(2026, 10, 29, 12, 0, tzinfo=UTC)
SLUG = "test-world"
TEST_LOCK = 999_001  # not the real key: a running dev server must not break the tests


@pytest.fixture
async def world(db_session: AsyncSession) -> Company:
    return await build_world(db_session, small_scenario(), FakeRouter())


async def run_ticks(session: AsyncSession, n: int) -> None:
    for _ in range(n):
        await step(session, SLUG)


async def first_departure(session: AsyncSession, company: Company) -> Shipment:
    return (
        await session.scalars(
            select(Shipment)
            .where(Shipment.company_id == company.id)
            .order_by(Shipment.planned_departure_at)
            .limit(1)
            .execution_options(populate_existing=True)
        )
    ).one()


# --- clock


def test_clock_advance_is_a_fixed_step() -> None:
    clock = SimClock(tick=0, sim_time=START, speed=10)
    clock.advance()
    clock.advance()
    assert (clock.tick, clock.now()) == (2, START + timedelta(seconds=120))


def test_real_interval_depends_on_speed() -> None:
    assert SimClock(0, START, speed=0).real_interval_s() is None
    assert SimClock(0, START, speed=1).real_interval_s() == 1
    assert SimClock(0, START, speed=10).real_interval_s() == 0.1


def test_app_never_reads_the_wall_clock() -> None:
    wall = re.compile(r"datetime\.(now|utcnow|today)\(|date\.today\(|time\.time\(|func\.now\(")
    app_dir = Path(__file__).parents[1] / "app"
    guilty = [f.name for f in app_dir.rglob("*.py") if wall.search(f.read_text("utf-8"))]
    assert guilty == ["auth.py"]  # a login session lasts 12 real hours, not simulated ones


# --- tick


async def test_truck_departs_on_time_then_moves_speed_times_dt(
    db_session: AsyncSession, world: Company
) -> None:
    planned = (await first_departure(db_session, world)).planned_departure_at
    ticks = -(-(planned - START).total_seconds() // 60)  # rounded up to a whole tick

    await run_ticks(db_session, int(ticks) - 1)
    assert (await first_departure(db_session, world)).status == "planned"
    await run_ticks(db_session, 1)
    shipment = await first_departure(db_session, world)
    assert shipment.status == "in_transit"
    assert shipment.departed_at == START + timedelta(minutes=ticks)

    await run_ticks(db_session, 1)
    along = func.ST_Length(  # metres from the start of the route to the truck
        cast(
            func.ST_LineSubstring(
                Route.geom, 0, func.ST_LineLocatePoint(Route.geom, Truck.position)
            ),
            Geography,
        )
    )
    row = (
        await db_session.execute(
            select(Truck.progress_m, Truck.speed_mps, along.label("along"))
            .join(Route, Route.id == Truck.route_id)
            .where(Truck.id == shipment.truck_id)
        )
    ).one()
    assert row.progress_m == pytest.approx(row.speed_mps * 60)
    assert row.along == pytest.approx(row.progress_m, abs=1)


async def test_trucks_stop_exactly_at_the_destination(
    db_session: AsyncSession, world: Company
) -> None:
    await run_ticks(db_session, 120)  # 2 hours: every trip is over

    rows = (
        await db_session.execute(
            select(
                Truck.status,
                Truck.progress_m,
                Route.length_m,
                func.ST_Distance(
                    cast(Truck.position, Geography), cast(func.ST_EndPoint(Route.geom), Geography)
                ).label("gap_m"),
                Shipment.status.label("shipment"),
                Shipment.departed_at,
                Shipment.delivered_at,
                Truck.speed_mps,
            )
            .join(Route, Route.id == Truck.route_id)
            .join(Shipment, Shipment.truck_id == Truck.id)
            .where(Truck.company_id == world.id)
        )
    ).all()
    assert len(rows) == 6
    for row in rows:
        assert (row.status, row.shipment) == ("arrived", "delivered")
        assert row.progress_m == row.length_m
        assert row.gap_m < 0.01
        # Delivered on the first tick after the last metre, not at the end of the run.
        trip = (row.delivered_at - row.departed_at).total_seconds()
        assert 0 <= trip - row.length_m / row.speed_mps < 60


async def test_statement_count_does_not_grow_with_the_fleet(db_session: AsyncSession) -> None:
    connection = (await db_session.connection()).sync_connection
    count = 0

    def on_execute(*_: object) -> None:
        nonlocal count
        count += 1

    async def statements_for(trucks_per_warehouse: int) -> int:
        nonlocal count
        scenario = small_scenario(trucks_per_warehouse=trucks_per_warehouse)
        await build_world(db_session, scenario, FakeRouter())
        await run_ticks(db_session, 20)
        count = 0
        await run_ticks(db_session, 1)
        return count

    event.listen(connection, "before_cursor_execute", on_execute)
    assert await statements_for(1) == await statements_for(10) == 6  # 2 reads + 4 updates


async def positions(session: AsyncSession) -> list[tuple]:
    rows = await session.execute(
        select(Truck.code, func.ST_X(Truck.position), func.ST_Y(Truck.position), Truck.status)
        .join(Company, Company.id == Truck.company_id)
        .where(Company.slug == SLUG)
        .order_by(Truck.code)
    )
    return [tuple(row) for row in rows]


async def test_same_seed_same_positions_at_same_sim_time(db_session: AsyncSession) -> None:
    # 40 minutes in: some trucks are still on the road.
    await build_world(db_session, small_scenario(), FakeRouter())
    await run_ticks(db_session, 40)
    first = await positions(db_session)

    await build_world(db_session, small_scenario(), FakeRouter())
    await run_ticks(db_session, 40)

    assert "in_transit" in {status for *_, status in first}
    assert await positions(db_session) == first


# --- leader


async def test_a_new_leader_resumes_from_the_saved_state(
    db_session: AsyncSession, world: Company
) -> None:
    saved = START + timedelta(minutes=500)
    await db_session.execute(
        update(SimState)
        .where(SimState.company_id == world.id)
        .values(tick=500, sim_time=saved, speed=1)
    )
    await step(db_session, SLUG)

    state = await db_session.get_one(SimState, world.id, populate_existing=True)
    assert (state.tick, state.sim_time) == (501, saved + timedelta(minutes=1))


async def test_paused_world_does_not_move(db_session: AsyncSession, world: Company) -> None:
    await db_session.execute(
        update(SimState).where(SimState.company_id == world.id).values(speed=0)
    )
    assert await step(db_session, SLUG) is None
    state = await db_session.get_one(SimState, world.id, populate_existing=True)
    assert state.tick == 0


async def test_only_one_leader_and_the_lock_dies_with_its_connection() -> None:
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    async with engine.connect() as second:
        async with engine.connect() as first:
            assert await try_lead(first, TEST_LOCK) is True
            assert await try_lead(second, TEST_LOCK) is False
        # `first` is closed now, as if its process had died.
        assert await try_lead(second, TEST_LOCK) is True
    await engine.dispose()


# --- API


@pytest.fixture
async def api(client: AsyncClient, db_session: AsyncSession, world: Company) -> AsyncClient:
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_company_slug] = lambda: SLUG
    await log_in(client)
    return client


async def test_speed_can_be_changed(api: AsyncClient) -> None:
    response = await api.post("/api/sim/speed", json={"speed": 10})
    assert response.status_code == 200
    assert (await api.get("/api/sim")).json() == {
        "tick": 0,
        "sim_time": "2026-10-29T12:00:00Z",
        "speed": 10,
    }


async def test_other_speeds_are_rejected(api: AsyncClient) -> None:
    assert (await api.post("/api/sim/speed", json={"speed": 5})).status_code == 422


async def test_unknown_world_is_a_404(api: AsyncClient) -> None:
    app.dependency_overrides[get_company_slug] = lambda: "test-missing"
    for path in ("/api/sim", "/api/world"):
        assert (await api.get(path)).status_code == 404


async def test_world_returns_geojson_lon_lat(api: AsyncClient) -> None:
    body = (await api.get("/api/world")).json()
    assert body["company"]["bbox"] == [-76, 39, -74, 41]
    first = body["warehouses"]["features"][0]
    assert first["properties"]["code"] == "A"
    assert first["geometry"] == {"type": "Point", "coordinates": [-75.2, 39.9]}
    assert body["routes"]["features"][0]["geometry"]["type"] == "LineString"


async def test_stream_starts_with_a_snapshot_then_follows_the_ticks(
    db_session: AsyncSession, world: Company
) -> None:
    @asynccontextmanager
    async def same_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    events = position_events(same_session, SLUG)

    snapshot = await anext(events)  # no tick has happened yet
    assert snapshot.startswith("id: 0\ndata: ") and snapshot.endswith("\n\n")
    data = json.loads(snapshot.split("data: ")[1])
    assert [t["code"] for t in data["trucks"]] == ["T01", "T02", "T03", "T04", "T05", "T06"]
    assert data["trucks"][0]["lon"] == -75.2

    await step(db_session, SLUG)
    assert (await anext(events)).startswith("id: 1\n")
