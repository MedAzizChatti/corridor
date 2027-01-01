"""One step of the world. A fixed number of SQL statements, however many trucks there are."""

from sqlalchemy import case, exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Hazard, Route, Shipment, SimState, Truck
from app.sim.clock import TICK_S, SimClock
from app.sim.route import point_at
from app.world.queries import active_hazards

STORM_SPEED = 0.7  # the share of its speed a truck keeps inside an active hazard (ADR 0034)

# The database does the work; no truck is loaded into Python, so there is nothing to sync.
NO_SYNC = {"synchronize_session": False}


async def tick(session: AsyncSession, company_id: int, clock: SimClock) -> None:
    """Apply the step that ends at clock.now(). The caller advances the clock and commits."""
    now = clock.now()

    # 0. Lock the trucks by id, like an approval does. An UPDATE alone locks them in any order,
    #    and two transactions that wait for each other are a deadlock.
    await session.execute(
        select(Truck.id)
        .where(Truck.company_id == company_id, Truck.status == "in_transit")
        .order_by(Truck.id)
        .with_for_update()
    )

    # 1. Move. LEAST(...) stops the truck exactly at the end of its route.
    in_storm = exists().where(
        active_hazards(company_id, now), func.ST_Intersects(Hazard.geom, Truck.position)
    )
    speed = Truck.speed_mps * case((in_storm, STORM_SPEED), else_=1.0)
    progress = func.least(Truck.progress_m + speed * TICK_S, Route.length_m)
    await session.execute(
        update(Truck)
        .where(
            Truck.route_id == Route.id,  # joins routes: UPDATE trucks ... FROM routes
            Truck.company_id == company_id,
            Truck.status == "in_transit",
        )
        .values(
            progress_m=progress,
            position=point_at(Route.geom, progress / Route.length_m),
            status=case((progress >= Route.length_m, "arrived"), else_="in_transit"),
        ),
        execution_options=NO_SYNC,
    )

    # 2. Arrive: deliver the shipments of trucks that have reached the end.
    await session.execute(
        update(Shipment)
        .where(
            Shipment.truck_id == Truck.id,
            Shipment.company_id == company_id,
            Shipment.status == "in_transit",
            Truck.status == "arrived",
        )
        .values(status="delivered", delivered_at=now),
        execution_options=NO_SYNC,
    )

    # 3. Depart: start the shipments that are due, and their trucks, in one statement.
    departed = (
        update(Shipment)
        .where(
            Shipment.company_id == company_id,
            Shipment.status == "planned",
            Shipment.planned_departure_at <= now,
        )
        .values(status="in_transit", departed_at=now)
        .returning(Shipment.truck_id, Shipment.route_id)
        .cte("departed")
    )
    await session.execute(
        update(Truck)
        .where(Truck.id == departed.c.truck_id, Truck.status == "idle")
        .values(status="in_transit", route_id=departed.c.route_id, progress_m=0),
        execution_options=NO_SYNC,
    )

    # 4. Save the clock in the same transaction, so time and positions never disagree.
    #    `speed` is not touched: it belongs to the API.
    await session.execute(
        update(SimState)
        .where(SimState.company_id == company_id)
        .values(tick=clock.tick, sim_time=now),
        execution_options=NO_SYNC,
    )
