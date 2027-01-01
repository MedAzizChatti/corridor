"""Turn a scenario into database rows. Same scenario and seed = same world."""

import random
from datetime import timedelta
from pathlib import Path

from geoalchemy2 import WKTElement
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Company, Hazard, Order, PastDelivery, Shipment, SimState, Truck, Warehouse
from app.world.hazards import hazard_area
from app.world.routing import Router, get_or_fetch_route
from app.world.scenario import Scenario
from app.world.weather import load_recording

WEATHER_DIR = Path(__file__).parents[2] / "scenarios" / "weather"


async def build_world(session: AsyncSession, scenario: Scenario, router: Router) -> Company:
    """Replace this scenario's world. Flushes but never commits: the caller decides."""
    # The only source of randomness. It is consumed in a fixed order; changing the order
    # of the calls below changes every world.
    rng = random.Random(scenario.seed)
    spec = scenario.shipments

    await session.execute(delete(Company).where(Company.slug == scenario.slug))

    x1, y1, x2, y2 = scenario.company.operating_area
    company = Company(
        slug=scenario.slug,
        name=scenario.company.name,
        timezone=scenario.company.timezone,
        display_units=scenario.company.display_units,
        operating_area=WKTElement(
            f"POLYGON(({x1} {y1}, {x2} {y1}, {x2} {y2}, {x1} {y2}, {x1} {y1}))", srid=4326
        ),
    )
    session.add(company)
    await session.flush()  # the INSERT gives us company.id
    session.add(SimState(company_id=company.id, sim_time=scenario.start_time))

    warehouses = [
        Warehouse(
            company_id=company.id,
            code=w.code,
            name=w.name,
            capacity_pallets=w.capacity_pallets,
            geom=WKTElement(f"POINT({w.lon} {w.lat})", srid=4326),
        )
        for w in scenario.warehouses
    ]
    session.add_all(warehouses)
    await session.flush()
    places = list(zip(scenario.warehouses, warehouses, strict=True))

    trucks: list[tuple[Truck, int]] = []  # the truck and the index of its home warehouse
    for home, (w, row) in enumerate(places):
        for _ in range(scenario.fleet.trucks_per_warehouse):
            truck = Truck(
                company_id=company.id,
                code=f"T{len(trucks) + 1:02d}",
                home_warehouse_id=row.id,
                speed_mps=rng.uniform(*scenario.fleet.speed_mps),
                position=WKTElement(f"POINT({w.lon} {w.lat})", srid=4326),
            )
            trucks.append((truck, home))
    session.add_all(truck for truck, _ in trucks)
    await session.flush()

    shipments: list[Shipment] = []
    for number, (truck, home) in enumerate(trucks, start=1):
        origin, origin_row = places[home]
        dest, dest_row = rng.choice([p for i, p in enumerate(places) if i != home])
        route = await get_or_fetch_route(
            session, router, (origin.lon, origin.lat), (dest.lon, dest.lat)
        )
        departure = scenario.start_time + timedelta(seconds=rng.randint(*spec.departure_window_s))
        shipments.append(
            Shipment(
                company_id=company.id,
                code=f"S{number:03d}",
                truck_id=truck.id,
                route_id=route.id,
                origin_warehouse_id=origin_row.id,
                destination_warehouse_id=dest_row.id,
                planned_departure_at=departure,
                planned_arrival_at=departure + timedelta(seconds=route.length_m / truck.speed_mps),
            )
        )
    session.add_all(shipments)
    await session.flush()

    order_number = 0
    for shipment in shipments:
        for _ in range(rng.randint(*spec.orders_per_shipment)):
            order_number += 1
            slack = timedelta(seconds=rng.randint(*spec.due_slack_s))
            session.add(
                Order(
                    company_id=company.id,
                    code=f"O{order_number:04d}",
                    shipment_id=shipment.id,
                    customer=rng.choice(spec.customers),
                    pallets=rng.randint(*spec.pallets),
                    note=scenario.order_notes.get(f"O{order_number:04d}"),
                    due_at=shipment.planned_arrival_at + slack,
                )
            )

    _add_history(session, scenario, warehouses)

    for hazard in scenario.hazards:
        area = hazard_area(
            load_recording(WEATHER_DIR / hazard.recording),
            hazard.kind,
            hazard.threshold,
            hazard.recorded_at,
            hazard.recorded_at + (hazard.ends_at - hazard.issued_at),
        )
        session.add(
            Hazard(
                company_id=company.id,
                code=hazard.code,
                name=hazard.name,
                kind=hazard.kind,
                threshold=hazard.threshold,
                peak=area.peak,
                issued_at=hazard.issued_at,
                ends_at=hazard.ends_at,
                geom=WKTElement(area.shape.wkt, srid=4326),
            )
        )
    await session.flush()
    return company


HISTORY_DAYS = 6  # with today: one week


def _add_history(session: AsyncSession, scenario: Scenario, warehouses: list[Warehouse]) -> None:
    """Finished deliveries of the days before. Each warehouse has its own punctuality."""
    # Its own random numbers, so that adding history did not change today's world.
    rng = random.Random(f"{scenario.seed}-history")
    for warehouse in warehouses:
        punctual = rng.uniform(0.65, 0.97)
        for day in range(1, HISTORY_DAYS + 1):
            for _ in range(scenario.fleet.trucks_per_warehouse):
                planned = scenario.start_time - timedelta(
                    days=day, seconds=-rng.randint(0, 10 * 3600)
                )
                late = rng.randint(20, 150) if rng.random() > punctual else rng.randint(-20, 12)
                session.add(
                    PastDelivery(
                        company_id=warehouse.company_id,
                        warehouse_id=warehouse.id,
                        planned_arrival_at=planned,
                        delivered_at=planned + timedelta(minutes=late),
                    )
                )
