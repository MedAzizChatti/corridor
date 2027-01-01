from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Company, Order, Shipment, SimState, Truck, Warehouse
from app.world.builder import build_world
from app.world.routing import FakeRouter, LonLat, RouteResult, RoutingError
from app.world.scenario import load_scenario
from tests.factories import small_scenario


async def snapshot(session: AsyncSession, company: Company) -> list[tuple]:
    rows = await session.execute(
        select(
            Truck.code,
            Truck.speed_mps,
            Warehouse.code,
            Shipment.planned_departure_at,
            Shipment.planned_arrival_at,
            Order.code,
            Order.customer,
            Order.pallets,
            Order.due_at,
        )
        .join(Shipment, Shipment.truck_id == Truck.id)
        .join(Warehouse, Warehouse.id == Shipment.destination_warehouse_id)
        .join(Order, Order.shipment_id == Shipment.id)
        .where(Truck.company_id == company.id)
        .order_by(Order.code)
    )
    return [tuple(row) for row in rows]


async def test_counts_match_the_scenario(db_session: AsyncSession) -> None:
    company = await build_world(db_session, small_scenario(), FakeRouter())

    async def count(model: type) -> int | None:
        return await db_session.scalar(
            select(func.count()).select_from(model).where(model.company_id == company.id)
        )

    assert await count(Warehouse) == 3
    assert await count(Truck) == 6
    assert await count(Shipment) == 6
    with_orders = await db_session.scalar(
        select(func.count(Order.shipment_id.distinct())).where(Order.company_id == company.id)
    )
    assert with_orders == 6
    state = await db_session.get_one(SimState, company.id)
    assert state.tick == 0


async def test_same_seed_same_world(db_session: AsyncSession) -> None:
    first = await snapshot(
        db_session, await build_world(db_session, small_scenario(), FakeRouter())
    )
    again = await snapshot(
        db_session, await build_world(db_session, small_scenario(), FakeRouter())
    )
    assert first and first == again


async def test_different_seed_different_world(db_session: AsyncSession) -> None:
    one = await snapshot(
        db_session, await build_world(db_session, small_scenario(seed=1), FakeRouter())
    )
    two = await snapshot(
        db_session, await build_world(db_session, small_scenario(seed=2), FakeRouter())
    )
    assert one != two


async def test_no_shipment_goes_to_its_own_warehouse(db_session: AsyncSession) -> None:
    company = await build_world(db_session, small_scenario(), FakeRouter())
    loops = await db_session.scalar(
        select(func.count())
        .select_from(Shipment)
        .where(
            Shipment.company_id == company.id,
            Shipment.origin_warehouse_id == Shipment.destination_warehouse_id,
        )
    )
    assert loops == 0


async def test_rebuild_reuses_cached_routes(db_session: AsyncSession) -> None:
    router = FakeRouter()
    await build_world(db_session, small_scenario(), router)
    calls = router.calls
    await build_world(db_session, small_scenario(), router)
    assert router.calls == calls


def test_warehouse_outside_operating_area_is_rejected() -> None:
    swapped = {"code": "OOPS", "name": "x", "lon": 39.9, "lat": -75.2, "capacity_pallets": 1}
    fine = {"code": "OK", "name": "x", "lon": -75.2, "lat": 39.9, "capacity_pallets": 1}
    with pytest.raises(ValidationError, match="OOPS.*check .lon, lat. order"):
        small_scenario(warehouses=[fine, swapped])


async def test_routing_failure_leaves_no_partial_world(db_session: AsyncSession) -> None:
    class FailsOnSecondCall(FakeRouter):
        async def route(self, origin: LonLat, dest: LonLat) -> RouteResult:
            if self.calls == 1:
                raise RoutingError(origin, dest, "HTTP 429")
            return await super().route(origin, dest)

    with pytest.raises(RoutingError):
        await build_world(db_session, small_scenario(), FailsOnSecondCall())
    await db_session.rollback()  # what `async with SessionLocal()` does in the CLI

    left = await db_session.scalar(select(Company.id).where(Company.slug == "test-world"))
    assert left is None


def test_us_east_yaml_loads() -> None:
    scenario = load_scenario(Path(__file__).parents[1] / "scenarios/us_east.yaml")
    assert len(scenario.warehouses) == 6


def test_spain_valencia_yaml_loads() -> None:
    scenario = load_scenario(Path(__file__).parents[1] / "scenarios/spain_valencia.yaml")
    assert scenario.slug == "levante-valencia"
    assert scenario.company.timezone == "Europe/Madrid"
    assert scenario.company.display_units == "metric"
    assert [h.kind for h in scenario.hazards] == ["rain"]
