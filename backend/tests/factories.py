"""Small helpers that build valid rows for tests."""

from geoalchemy2 import WKTElement
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.auth import Actor
from app.models import Company, Shipment, Truck, Warehouse
from app.world.scenario import Scenario

DISPATCHER = Actor("dana", "dispatcher")
PHILADELPHIA = (-75.17, 39.95)


def point(lon: float, lat: float) -> WKTElement:
    return WKTElement(f"POINT({lon} {lat})", srid=4326)


async def make_company(session: AsyncSession, slug: str = "test-co") -> Company:
    company = Company(
        slug=slug,
        name="Test Co",
        timezone="America/New_York",
        display_units="imperial",
        # A 1 x 1 degree box around Philadelphia.
        operating_area=WKTElement(
            "POLYGON((-75.67 39.45, -74.67 39.45, -74.67 40.45, -75.67 40.45, -75.67 39.45))",
            srid=4326,
        ),
    )
    session.add(company)
    await session.flush()
    return company


async def make_warehouse(
    session: AsyncSession, company: Company, code: str = "WH-PHL"
) -> Warehouse:
    warehouse = Warehouse(
        company_id=company.id,
        code=code,
        name="Philadelphia",
        capacity_pallets=100,
        geom=point(*PHILADELPHIA),
    )
    session.add(warehouse)
    await session.flush()
    return warehouse


async def make_truck(
    session: AsyncSession, warehouse: Warehouse, code: str = "T01", status: str = "idle"
) -> Truck:
    truck = Truck(
        company_id=warehouse.company_id,
        code=code,
        home_warehouse_id=warehouse.id,
        status=status,
        speed_mps=25.0,
        position=point(*PHILADELPHIA),
    )
    session.add(truck)
    await session.flush()
    return truck


def small_scenario(seed: int = 1, trucks_per_warehouse: int = 2, **changes: object) -> Scenario:
    """Three warehouses near Philadelphia, trips of 30 to 60 km."""
    data: dict[str, object] = {
        "slug": "test-world",
        "seed": seed,
        "start_time": "2026-10-29T12:00:00Z",
        "company": {
            "name": "Test Co",
            "timezone": "America/New_York",
            "display_units": "imperial",
            "operating_area": [-76, 39, -74, 41],
        },
        "warehouses": [
            {"code": "A", "name": "A", "lon": -75.2, "lat": 39.9, "capacity_pallets": 10},
            {"code": "B", "name": "B", "lon": -74.8, "lat": 40.2, "capacity_pallets": 10},
            {"code": "C", "name": "C", "lon": -75.5, "lat": 40.3, "capacity_pallets": 10},
        ],
        "fleet": {"trucks_per_warehouse": trucks_per_warehouse, "speed_mps": [20, 30]},
        "shipments": {
            "departure_window_s": [0, 1800],
            "orders_per_shipment": [1, 3],
            "pallets": [1, 5],
            "due_slack_s": [600, 1200],
            "customers": ["X", "Y"],
        },
    }
    return Scenario.model_validate(data | changes)


def long_trips(slug: str = "test-world") -> Scenario:
    """One truck per warehouse, trips of about 170 km: time to turn. All leave at once."""

    def at(code: str, lon: float, lat: float) -> dict[str, object]:
        return {"code": code, "name": code, "lon": lon, "lat": lat, "capacity_pallets": 10}

    base = small_scenario(trucks_per_warehouse=1)
    return base.model_validate(
        base.model_dump()
        | {
            "slug": slug,
            "company": base.company.model_dump() | {"operating_area": (-77, 39, -73, 43)},
            "warehouses": [at("A", -76, 40), at("B", -74, 40), at("C", -75, 41.5)],
            "shipments": base.shipments.model_dump()
            | {"departure_window_s": (0, 0), "orders_per_shipment": (1, 1), "pallets": (6, 6)},
        }
    )


async def trip_to_change(
    session: AsyncSession | AsyncConnection, company_id: int
) -> tuple[str, str]:
    """A shipment, and a warehouse it does not go to and does not come from."""
    rows = await session.execute(
        select(Shipment.code, Warehouse.code)
        .join(Warehouse, Warehouse.company_id == Shipment.company_id)
        .where(
            Shipment.company_id == company_id,
            Warehouse.id != Shipment.destination_warehouse_id,
            Warehouse.id != Shipment.origin_warehouse_id,
        )
        .order_by(Shipment.code)
        .limit(1)
    )
    shipment, warehouse = rows.one()
    return shipment, warehouse


async def log_in(client: AsyncClient, role: str = "manager") -> None:
    """The client keeps the cookie. The app must already use the test database."""
    response = await client.post("/api/auth/demo", json={"role": role})
    assert response.status_code == 200, response.text
