"""The database itself must refuse a broken world, whatever the Python code does."""

from datetime import UTC, datetime, timedelta

import pytest
from geoalchemy2 import WKTElement
from sqlalchemy import delete, func, select
from sqlalchemy.exc import DBAPIError, IntegrityError, InvalidRequestError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import joinedload

from app.models import Company, Order, Route, Shipment, SimState, Truck, Warehouse
from app.settings import get_settings
from tests.factories import PHILADELPHIA, make_company, make_truck, make_warehouse

START = datetime(2026, 10, 29, 12, 0, tzinfo=UTC)


async def test_point_round_trips_as_lon_lat(db_session: AsyncSession) -> None:
    warehouse = await make_warehouse(db_session, await make_company(db_session))

    row = await db_session.execute(
        select(func.ST_X(Warehouse.geom), func.ST_Y(Warehouse.geom)).where(
            Warehouse.id == warehouse.id
        )
    )

    assert row.one() == PHILADELPHIA  # X = lon, Y = lat


async def test_wrong_srid_is_rejected(db_session: AsyncSession) -> None:
    company = await make_company(db_session)
    db_session.add(
        Warehouse(
            company_id=company.id,
            code="WH-BAD",
            name="Wrong SRID",
            capacity_pallets=1,
            geom=func.ST_Transform(func.ST_GeomFromEWKT("SRID=4326;POINT(-75.17 39.95)"), 3857),
        )
    )

    with pytest.raises(DBAPIError, match="SRID"):
        await db_session.flush()


async def test_truck_status_check_constraint(db_session: AsyncSession) -> None:
    warehouse = await make_warehouse(db_session, await make_company(db_session))

    with pytest.raises(IntegrityError, match="ck_trucks_status"):
        await make_truck(db_session, warehouse, status="flying")


async def test_warehouse_code_unique_per_company(db_session: AsyncSession) -> None:
    first = await make_company(db_session, slug="test-a")
    second = await make_company(db_session, slug="test-b")
    await make_warehouse(db_session, first, code="WH-1")
    await make_warehouse(db_session, second, code="WH-1")  # another company: fine

    with pytest.raises(IntegrityError, match="uq_warehouses_company_id_code"):
        await make_warehouse(db_session, first, code="WH-1")


async def test_lazy_load_raises(db_session: AsyncSession) -> None:
    warehouse = await make_warehouse(db_session, await make_company(db_session))
    truck_id = (await make_truck(db_session, warehouse)).id
    db_session.expunge_all()  # forget the loaded objects, so the next reads hit the database

    truck = (await db_session.execute(select(Truck).where(Truck.id == truck_id))).scalar_one()
    with pytest.raises(InvalidRequestError, match="lazy='raise'"):
        _ = truck.home_warehouse

    db_session.expunge_all()
    truck = (
        await db_session.execute(
            select(Truck).where(Truck.id == truck_id).options(joinedload(Truck.home_warehouse))
        )
    ).scalar_one()
    assert truck.home_warehouse.code == "WH-PHL"


async def test_deleting_a_company_deletes_its_world(db_session: AsyncSession) -> None:
    company = await make_company(db_session)
    warehouse = await make_warehouse(db_session, company)
    other = await make_warehouse(db_session, company, code="WH-2")
    truck = await make_truck(db_session, warehouse)
    route = Route(
        cache_key="test:cascade",
        provider="test",
        geom=WKTElement("LINESTRING(-75.17 39.95, -75.0 40.0)", srid=4326),
        length_m=15_000.0,
        duration_s=600.0,
    )
    db_session.add(route)
    await db_session.flush()
    shipment = Shipment(
        company_id=company.id,
        code="S01",
        truck_id=truck.id,
        route_id=route.id,
        origin_warehouse_id=warehouse.id,
        destination_warehouse_id=other.id,
        planned_departure_at=START,
        planned_arrival_at=START + timedelta(seconds=600),
    )
    db_session.add(shipment)
    await db_session.flush()
    db_session.add(
        Order(
            company_id=company.id,
            code="O01",
            shipment_id=shipment.id,
            customer="Test Customer",
            pallets=2,
            due_at=START + timedelta(hours=1),
        )
    )
    db_session.add(SimState(company_id=company.id, sim_time=START))
    await db_session.flush()

    await db_session.execute(delete(Company).where(Company.id == company.id))

    for model in (Warehouse, Truck, Shipment, Order, SimState):
        count = select(func.count()).select_from(model).where(model.company_id == company.id)
        assert await db_session.scalar(count) == 0, model.__name__
    # Routes are a shared cache: they survive.
    assert await db_session.scalar(select(Route.id).where(Route.cache_key == "test:cascade"))


async def test_commit_inside_a_test_is_rolled_back(db_session: AsyncSession) -> None:
    # Guards the fixture: a session.commit() must stay inside the test's outer transaction.
    await make_company(db_session, slug="test-commit")
    await db_session.commit()

    other = create_async_engine(get_settings().database_url)
    async with other.connect() as conn:
        seen = await conn.scalar(select(Company.id).where(Company.slug == "test-commit"))
    await other.dispose()
    assert seen is None
