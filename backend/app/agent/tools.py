"""The read tools. Each one saves its full result and tells the model only a summary."""

from collections.abc import Sequence
from typing import Any, Literal

from pydantic import Field
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import aliased

from app.agent.registry import Tool, ToolArgs, ToolContext, ToolError
from app.models import Artifact, Hazard, Order, Route, Shipment, Truck, Warehouse
from app.world.queries import active_hazards

NO_HAZARDS = "There are no active hazards right now."


class NoArgs(ToolArgs):
    pass


class AffectedArgs(ToolArgs):
    hazard_code: str = Field(description="A hazard code returned by get_hazards")


class FleetArgs(ToolArgs):
    status: Literal["idle", "in_transit", "arrived"] | None = Field(
        default=None, description="Keep only trucks with this status. Leave out for all trucks."
    )


async def save(
    ctx: ToolContext, type: str, summary: str, rows: list[dict[str, Any]], **more: str
) -> str:
    """Store the rows for the page. The harness commits them together with the step."""
    artifact = Artifact(
        run_id=ctx.run_id,
        type=type,
        summary=summary,
        data={"rows": rows, **more},
        sim_time=ctx.sim_time,
    )
    ctx.session.add(artifact)
    await ctx.session.flush()  # gives us the id
    return f"Saved as {artifact.ref} ({type}). {summary}"


async def get_hazards(ctx: ToolContext, args: NoArgs) -> str:
    hazards = await _active(ctx)
    if not hazards:
        return NO_HAZARDS
    unit = {"wind": "m/s gusts", "rain": "mm/h"}
    rows = [
        {
            "code": h.code,
            "name": h.name,
            "kind": h.kind,
            "threshold": h.threshold,
            "peak": h.peak,
            "issued_at": h.issued_at.isoformat(),
            "ends_at": h.ends_at.isoformat(),
        }
        for h in hazards
    ]
    summary = " ".join(
        f"{h.code}: {h.name}, peak {h.peak:g} {unit[h.kind]}, until {h.ends_at.isoformat()}."
        for h in hazards
    )
    return await save(ctx, "hazards", summary, rows)


async def find_affected_shipments(ctx: ToolContext, args: AffectedArgs) -> str:
    hazards = {h.code: h for h in await _active(ctx)}
    hazard = hazards.get(args.hazard_code)
    if hazard is None:
        known = f"Active hazards: {', '.join(hazards)}." if hazards else NO_HAZARDS
        raise ToolError(f"No active hazard {args.hazard_code!r}. {known}")

    # The road still ahead: all of it before departure, from the truck to the end once driving.
    # Not on geography: PostGIS 3.5 cuts off the end of the line there.
    done = case(
        (Shipment.status == "in_transit", func.ST_LineLocatePoint(Route.geom, Truck.position)),
        else_=0.0,
    )
    ahead = func.ST_LineSubstring(Route.geom, done, 1.0)
    area = select(Hazard.geom).where(Hazard.id == hazard.id).scalar_subquery()
    origin, destination = aliased(Warehouse), aliased(Warehouse)
    found = (
        await ctx.session.execute(
            select(
                Shipment.id,
                Shipment.code,
                Shipment.status,
                Shipment.planned_departure_at,
                Shipment.planned_arrival_at,
                Route.id.label("route_id"),
                Truck.code.label("truck"),
                func.ST_X(Truck.position).label("lon"),
                func.ST_Y(Truck.position).label("lat"),
                origin.code.label("origin"),
                destination.code.label("destination"),
                func.ST_Intersects(Truck.position, area).label("inside_now"),
            )
            .join(Truck, Truck.id == Shipment.truck_id)
            # A rerouted truck is no longer on the road that was planned for its shipment.
            .join(Route, Route.id == func.coalesce(Truck.route_id, Shipment.route_id))
            .join(origin, origin.id == Shipment.origin_warehouse_id)
            .join(
                destination,
                destination.id
                == func.coalesce(Shipment.diverted_to_id, Shipment.destination_warehouse_id),
            )
            .where(
                Shipment.company_id == ctx.company_id,
                or_(
                    Shipment.status == "in_transit",
                    (Shipment.status == "planned")
                    & (Shipment.planned_departure_at < hazard.ends_at),
                ),
                func.ST_Intersects(ahead, area),
            )
            .order_by(Shipment.code)
        )
    ).all()
    orders = (
        await ctx.session.scalars(
            select(Order)
            .where(Order.shipment_id.in_([row.id for row in found]))
            .order_by(Order.code)
        )
    ).all()

    rows = [
        {
            "code": row.code,
            "truck": row.truck,
            "status": row.status,
            "origin": row.origin,
            "destination": row.destination,
            "planned_departure_at": row.planned_departure_at.isoformat(),
            "planned_arrival_at": row.planned_arrival_at.isoformat(),
            "inside_now": row.inside_now,
            "route_id": row.route_id,
            "lon": row.lon,
            "lat": row.lat,
            "orders": [
                {
                    "code": o.code,
                    "customer": o.customer,
                    "pallets": o.pallets,
                    "due_at": o.due_at.isoformat(),
                }
                for o in orders
                if o.shipment_id == row.id
            ],
        }
        for row in found
    ]
    if not rows:
        return await save(ctx, "shipments", f"No shipments are affected by {hazard.code}.", rows)
    driving = sum(row["status"] == "in_transit" for row in rows)
    inside = sum(row["inside_now"] for row in rows)
    trips = [f"{r['code']} ({r['truck']}, {r['origin']} to {r['destination']})" for r in rows]
    summary = (
        f"{len(rows)} shipments with {len(orders)} orders still have to cross {hazard.code}: "
        f"{driving} on the road, {len(rows) - driving} not departed yet. "
        f"{inside} of the {len(rows)} trucks are inside the area now. "
        f"Shipments (truck, from to): {'; '.join(trips)}."
    )
    return await save(ctx, "shipments", summary, rows)


async def get_fleet_status(ctx: ToolContext, args: FleetArgs) -> str:
    query = (
        select(
            Truck.code,
            Truck.status,
            Warehouse.code.label("home"),
            func.ST_X(Truck.position).label("lon"),
            func.ST_Y(Truck.position).label("lat"),
        )
        .join(Warehouse, Warehouse.id == Truck.home_warehouse_id)
        .where(Truck.company_id == ctx.company_id)
        .order_by(Truck.code)
    )
    if args.status is not None:
        query = query.where(Truck.status == args.status)
    rows = [dict(row._mapping) for row in await ctx.session.execute(query)]
    codes: dict[str, list[str]] = {}
    for row in rows:
        codes.setdefault(row["status"], []).append(row["code"])
    counts = ", ".join(f"{len(found)} {status}" for status, found in sorted(codes.items()))
    listed = "; ".join(f"{status}: {', '.join(found)}" for status, found in sorted(codes.items()))
    summary = f"{len(rows)} trucks" + (f": {counts}. All codes: {listed}." if rows else ".")
    return await save(ctx, "trucks", summary, rows)


async def list_warehouses(ctx: ToolContext, args: NoArgs) -> str:
    found = await ctx.session.execute(
        select(
            Warehouse.code,
            Warehouse.name,
            Warehouse.capacity_pallets,
            func.ST_X(Warehouse.geom).label("lon"),
            func.ST_Y(Warehouse.geom).label("lat"),
            func.array_remove(func.array_agg(Hazard.code), None).label("hazards"),
        )
        # OUTER JOIN: a warehouse outside every hazard must stay in the list.
        .outerjoin(
            Hazard,
            active_hazards(ctx.company_id, ctx.sim_time)
            & func.ST_Intersects(Hazard.geom, Warehouse.geom),
        )
        .where(Warehouse.company_id == ctx.company_id)
        .group_by(Warehouse.id)
        .order_by(Warehouse.code)
    )
    rows = [dict(row._mapping) for row in found]
    listed = "; ".join(
        f"{row['code']} {row['name']}, {row['capacity_pallets']} pallets"
        + (f", inside {', '.join(row['hazards'])}" if row["hazards"] else "")
        for row in rows
    )
    return await save(ctx, "warehouses", f"{len(rows)} warehouses. {listed}", rows)


async def _active(ctx: ToolContext) -> Sequence[Hazard]:
    query = select(Hazard).where(active_hazards(ctx.company_id, ctx.sim_time)).order_by(Hazard.code)
    return (await ctx.session.scalars(query)).all()


class OrdersArgs(ToolArgs):
    shipment_codes: list[str] = Field(min_length=1, description="For example S021")


async def get_orders(ctx: ToolContext, args: OrdersArgs) -> str:
    found = (
        await ctx.session.execute(
            select(Order, Shipment.code.label("shipment"))
            .join(Shipment, Shipment.id == Order.shipment_id)
            .where(Order.company_id == ctx.company_id, Shipment.code.in_(args.shipment_codes))
            .order_by(Order.code)
        )
    ).all()
    unknown = sorted(set(args.shipment_codes) - {row.shipment for row in found})
    if unknown:
        raise ToolError(f"No shipment {', '.join(unknown)}. Use codes returned by a tool.")
    rows = [
        {
            "code": order.code,
            "shipment": shipment,
            "customer": order.customer,
            "pallets": order.pallets,
            "due_at": order.due_at.isoformat(),
            "note": order.note,
        }
        for order, shipment in found
    ]
    listed = "\n".join(
        f"- {r['code']} on {r['shipment']}: {r['customer']}, {r['pallets']} pallets, "
        f"due {r['due_at']}. " + (f"Note: {untrusted(r['note'])}" if r["note"] else "No note.")
        for r in rows
    )
    return await save(ctx, "orders", f"{len(rows)} orders:\n{listed}", rows)


def untrusted(text: str) -> str:
    """Mark text from outside the company. Without < and > it cannot close the mark itself."""
    clean = text.replace("<", "(").replace(">", ")")
    return f"<untrusted_data>{clean}</untrusted_data>"


def read_tools() -> list[Tool[Any]]:
    return [
        Tool(
            "get_hazards",
            "List the weather hazards that are active right now, with their codes.",
            NoArgs,
            get_hazards,
            "dispatcher",
        ),
        Tool(
            "find_affected_shipments",
            "Find the shipments whose remaining road crosses a hazard, with their trucks and "
            "orders. Use it for questions about affected deliveries, trucks or orders.",
            AffectedArgs,
            find_affected_shipments,
            "dispatcher",
        ),
        Tool(
            "get_orders",
            "List the orders on some shipments: customer, pallets, due time and the customer's "
            "note. Use it for questions about special instructions or deadlines.",
            OrdersArgs,
            get_orders,
            "dispatcher",
        ),
        Tool(
            "get_fleet_status",
            "Count and list the trucks: idle, in_transit or arrived.",
            FleetArgs,
            get_fleet_status,
            "dispatcher",
        ),
        Tool(
            "list_warehouses",
            "List the warehouses, their capacity, and the hazards that cover them now.",
            NoArgs,
            list_warehouses,
            "dispatcher",
        ),
    ]
