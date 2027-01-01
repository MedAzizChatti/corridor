"""Tools whose result is a picture: today's schedule (Gantt) and on-time numbers (chart)."""

from datetime import timedelta
from typing import Any, Literal

from pydantic import Field
from sqlalchemy import Numeric, case, cast, func, select, union_all
from sqlalchemy.orm import aliased

from app.agent.registry import Tool, ToolArgs, ToolContext
from app.agent.tools import NoArgs, save
from app.models import Company, PastDelivery, Route, Shipment, Truck, Warehouse
from app.sim.eta import arrival, storm_on_roads
from app.sim.tick import STORM_SPEED

LATE_AFTER = timedelta(minutes=15)  # a delivery up to 15 minutes late still counts as on time


async def get_schedule(ctx: ToolContext, args: NoArgs) -> str:
    """Planned against expected arrival for every delivery of today."""
    origin, planned_to, diverted_to = aliased(Warehouse), aliased(Warehouse), aliased(Warehouse)
    trips = (
        await ctx.session.execute(
            select(
                Shipment.code,
                Shipment.status,
                Shipment.planned_departure_at,
                Shipment.planned_arrival_at,
                Shipment.departed_at,
                Shipment.delivered_at,
                Truck.code.label("truck"),
                Truck.speed_mps,
                Truck.progress_m,
                Route.id.label("route_id"),
                Route.length_m,
                origin.code.label("origin"),
                func.coalesce(diverted_to.code, planned_to.code).label("destination"),
                Shipment.diverted_to_id.is_not(None).label("diverted"),
            )
            .join(Truck, Truck.id == Shipment.truck_id)
            .join(Route, Route.id == func.coalesce(Truck.route_id, Shipment.route_id))
            .join(origin, origin.id == Shipment.origin_warehouse_id)
            .join(planned_to, planned_to.id == Shipment.destination_warehouse_id)
            .outerjoin(diverted_to, diverted_to.id == Shipment.diverted_to_id)
            .where(Shipment.company_id == ctx.company_id)
            .order_by(Shipment.planned_departure_at, Shipment.code)
        )
    ).all()
    storm = await storm_on_roads(
        ctx.session, ctx.company_id, ctx.sim_time, {trip.route_id for trip in trips}
    )
    rows: list[dict[str, Any]] = []
    for trip in trips:
        expected = trip.delivered_at or arrival(
            ctx.sim_time,
            trip.progress_m if trip.status == "in_transit" else 0.0,
            trip.length_m,
            trip.speed_mps,
            storm.get(trip.route_id, []),
            departs_at=trip.planned_departure_at if trip.status == "planned" else None,
        )
        delay = expected - trip.planned_arrival_at
        rows.append(
            {
                "code": trip.code,
                "truck": trip.truck,
                "status": trip.status,
                "origin": trip.origin,
                "destination": trip.destination,
                "diverted": trip.diverted,
                "planned_departure": trip.planned_departure_at.isoformat(),
                "departure": (trip.departed_at or trip.planned_departure_at).isoformat(),
                "planned_arrival": trip.planned_arrival_at.isoformat(),
                "expected_arrival": expected.isoformat(),
                "delay_min": round(delay.total_seconds() / 60),
                "late": delay > LATE_AFTER,
            }
        )
    late = sorted((r for r in rows if r["late"]), key=lambda r: -r["delay_min"])
    listed = "; ".join(f"{r['code']} ({r['truck']}) +{r['delay_min']} min" for r in late)
    diverted = [r["code"] for r in rows if r["diverted"]]
    summary = (
        f"{len(rows)} deliveries today, {len(late)} more than 15 minutes late"
        + (f", worst first: {listed}." if late else ".")
        + (f" Sent to another warehouse: {', '.join(diverted)}." if diverted else "")
        + f" Expected times assume {STORM_SPEED:.0%} of the normal speed inside the active hazards."
    )
    return await save(ctx, "schedule", summary, rows)


class MetricsArgs(ToolArgs):
    metric: Literal["on_time_rate", "average_delay", "deliveries"]
    group_by: Literal["warehouse", "day"] = Field(
        description="warehouse = where the goods arrive, day = the local date"
    )
    days: int = Field(default=7, ge=1, le=7, description="How many days back. 7 = this week")


async def query_metrics(ctx: ToolContext, args: MetricsArgs) -> str:
    """Fixed choices instead of SQL written by the model: nothing to inject, nothing to check."""
    company = await ctx.session.get_one(Company, ctx.company_id)
    finished = union_all(
        select(
            PastDelivery.warehouse_id, PastDelivery.planned_arrival_at, PastDelivery.delivered_at
        ).where(PastDelivery.company_id == ctx.company_id),
        select(
            func.coalesce(Shipment.diverted_to_id, Shipment.destination_warehouse_id),
            Shipment.planned_arrival_at,
            Shipment.delivered_at,
        ).where(Shipment.company_id == ctx.company_id, Shipment.status == "delivered"),
    ).subquery()
    delay = finished.c.delivered_at - finished.c.planned_arrival_at
    value = {
        "on_time_rate": func.avg(case((delay <= LATE_AFTER, 1.0), else_=0.0)),
        "average_delay": func.avg(func.extract("epoch", delay)) / 60,
        "deliveries": func.count(),
    }[args.metric]
    # Rounded once, here: Python and JavaScript round 62.5 differently.
    value = func.round(cast(value, Numeric), 2 if args.metric == "on_time_rate" else 0)
    day = func.to_char(func.timezone(company.timezone, finished.c.delivered_at), "YYYY-MM-DD")
    group = Warehouse.code if args.group_by == "warehouse" else day
    found = await ctx.session.execute(
        select(group.label("code"), value.label("value"), func.count().label("deliveries"))
        .select_from(finished)
        .join(Warehouse, Warehouse.id == finished.c.warehouse_id)
        .where(finished.c.delivered_at > ctx.sim_time - timedelta(days=args.days))
        .group_by(group)
        .order_by(value.desc() if args.group_by == "warehouse" else group, group)
    )
    rows = [
        {"code": row.code, "value": float(row.value), "deliveries": row.deliveries} for row in found
    ]
    if not rows:
        return f"No finished deliveries in the last {args.days} days."
    write = {
        "on_time_rate": lambda v: f"{v:.0%}",
        "average_delay": lambda v: f"{v:.0f} min",
        "deliveries": lambda v: f"{v:.0f}",
    }[args.metric]
    listed = "; ".join(f"{r['code']} {write(r['value'])} of {r['deliveries']}" for r in rows)
    if args.metric == "deliveries":
        listed = "; ".join(f"{r['code']} {write(r['value'])}" for r in rows)
    return await save(
        ctx,
        "metrics",
        f"{args.metric} by {args.group_by}, last {args.days} days: {listed}.",
        rows,
        metric=args.metric,
        group_by=args.group_by,
    )


def report_tools() -> list[Tool[Any]]:
    return [
        Tool(
            "get_schedule",
            "Planned and expected arrival of every delivery of today, and how late each one is. "
            "Use it for questions about delays and arrival times.",
            NoArgs,
            get_schedule,
            "dispatcher",
        ),
        Tool(
            "query_metrics",
            "Numbers about finished deliveries of the last days: on-time rate, average delay "
            "or count, by warehouse or by day.",
            MetricsArgs,
            query_metrics,
            "dispatcher",
        ),
    ]
