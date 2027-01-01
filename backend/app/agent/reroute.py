"""Reroute trucks to another warehouse: first a plan (numbers only), then a proposal (ADR 0031).

Nothing here changes the world. Only an approved proposal does.
"""

from datetime import timedelta
from typing import Any

from pydantic import Field
from sqlalchemy import func, literal, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import aliased

from app.agent.registry import Proposed, Tool, ToolArgs, ToolContext, ToolError
from app.agent.tools import save
from app.models import (
    Artifact,
    Hazard,
    Order,
    Proposal,
    ProposalLine,
    Route,
    Run,
    Shipment,
    Thread,
    Truck,
    Warehouse,
)
from app.sim.eta import arrival, storm_on_roads
from app.sim.route import point_at
from app.world.queries import active_hazards
from app.world.routing import get_or_fetch_route

EXIT_AHEAD = timedelta(minutes=45)  # time to decide before a truck reaches its exit
EXPIRES_AFTER = timedelta(hours=2)


class PlanArgs(ToolArgs):
    shipment_codes: list[str] = Field(min_length=1, description="For example ['S001', 'S004']")
    destination: str = Field(description="A warehouse code returned by list_warehouses")


class DraftArgs(ToolArgs):
    plan: str = Field(description="The id returned by plan_reroute, for example a_12")


class ApproveArgs(ToolArgs):
    proposal_id: int | None = Field(
        default=None, description="Leave out to see every transfer order that waits"
    )


async def plan_reroute(ctx: ToolContext, args: PlanArgs) -> str:
    warehouses = {
        row.code: row
        for row in await ctx.session.execute(
            select(
                Warehouse.id,
                Warehouse.code,
                (Warehouse.capacity_pallets - Warehouse.reserved_pallets).label("free"),
                func.ST_X(Warehouse.geom).label("lon"),
                func.ST_Y(Warehouse.geom).label("lat"),
            ).where(Warehouse.company_id == ctx.company_id)
        )
    }
    target = warehouses.get(args.destination)
    if target is None:
        raise ToolError(
            f"No warehouse {args.destination!r}. Warehouses: {', '.join(sorted(warehouses))}."
        )

    trips = await _trips(ctx, args.shipment_codes)
    rows: list[dict[str, Any]] = []
    left_out: list[str] = []
    for trip in trips:
        exit_m = trip.progress_m + trip.speed_mps * EXIT_AHEAD.total_seconds()
        if trip.status == "planned":
            left_out.append(f"{trip.code} has not left yet")
        elif trip.status == "delivered":
            left_out.append(f"{trip.code} is already delivered")
        elif trip.going_to == target.code:
            left_out.append(f"{trip.code} already goes to {target.code}")
        elif exit_m >= trip.length_m:
            left_out.append(f"{trip.code} arrives too soon to turn")
        else:
            rows.append(await _new_road(ctx, trip, target, exit_m))
    skipped = f" Not included: {'; '.join(left_out)}." if left_out else ""
    if not rows:
        return f"No plan: none of these shipments can be rerouted to {target.code}.{skipped}"

    pallets = sum(row["pallets"] for row in rows)
    listed = "; ".join(
        f"{r['code']} ({r['truck']}, was going to {r['old_destination']}, "
        f"{r['extra_km']:+d} km of road"
        f", km in the storm: {r['storm_km_old']} before, {r['storm_km_new']} after)"
        for r in rows
    )
    room = (
        f"{target.code} has room for {target.free}."
        if pallets <= target.free
        else f"TOO MUCH: {target.code} only has room for {target.free}. Plan fewer shipments."
    )
    return await save(
        ctx,
        "reroute_plan",
        f"Reroute {len(rows)} trucks with {pallets} pallets to {target.code}. {room} "
        f"Trucks: {listed}.{skipped} Nothing is changed yet.",
        rows,
    )


async def _trips(ctx: ToolContext, codes: list[str]) -> list[Any]:
    planned_to, diverted_to = aliased(Warehouse), aliased(Warehouse)
    pallets = (
        select(func.coalesce(func.sum(Order.pallets), 0))
        .where(Order.shipment_id == Shipment.id)
        .scalar_subquery()
    )
    found = (
        await ctx.session.execute(
            select(
                Shipment.id,
                Shipment.code,
                Shipment.status,
                Truck.id.label("truck_id"),
                Truck.code.label("truck"),
                Truck.speed_mps,
                Truck.progress_m,
                Route.id.label("route_id"),
                Route.length_m,
                func.ST_X(Truck.position).label("lon"),
                func.ST_Y(Truck.position).label("lat"),
                func.coalesce(diverted_to.code, planned_to.code).label("going_to"),
                pallets.label("pallets"),
            )
            .join(Truck, Truck.id == Shipment.truck_id)
            .join(Route, Route.id == func.coalesce(Truck.route_id, Shipment.route_id))
            .join(planned_to, planned_to.id == Shipment.destination_warehouse_id)
            .outerjoin(diverted_to, diverted_to.id == Shipment.diverted_to_id)
            .where(Shipment.company_id == ctx.company_id, Shipment.code.in_(codes))
            .order_by(Shipment.code)
        )
    ).all()
    unknown = sorted(set(codes) - {row.code for row in found})
    if unknown:
        raise ToolError(f"No shipment {', '.join(unknown)}. Use codes returned by a tool.")
    return list(found)


async def _new_road(ctx: ToolContext, trip: Any, target: Any, exit_m: float) -> dict[str, Any]:
    exit_point = point_at(Route.geom, exit_m / Route.length_m)
    lon, lat = (
        await ctx.session.execute(
            select(func.ST_X(exit_point), func.ST_Y(exit_point)).where(Route.id == trip.route_id)
        )
    ).one()
    leg = await get_or_fetch_route(ctx.session, ctx.router, (lon, lat), (target.lon, target.lat))
    new = await _join_roads(ctx, trip.route_id, exit_m, leg)
    # The old road is judged from the exit on: what comes before is driven in both cases.
    rest = func.ST_LineSubstring(Route.geom, func.ST_LineLocatePoint(Route.geom, exit_point), 1.0)
    storm_old = await _km_in_hazards(ctx, trip.route_id, rest)
    storm_new = await _km_in_hazards(ctx, leg.id, Route.geom)
    storm = await storm_on_roads(ctx.session, ctx.company_id, ctx.sim_time, [new.id])
    expected = arrival(
        ctx.sim_time, trip.progress_m, new.length_m, trip.speed_mps, storm.get(new.id, [])
    )
    return {
        "code": trip.code,
        "truck": trip.truck,
        "pallets": trip.pallets,
        "old_destination": trip.going_to,
        "destination": target.code,
        "exit_by": (ctx.sim_time + EXIT_AHEAD).isoformat(),
        "arrival": expected.isoformat(),
        "extra_km": round((new.length_m - trip.length_m) / 1000),
        "storm_km_old": storm_old,
        "storm_km_new": storm_new,
        "lon": trip.lon,
        "lat": trip.lat,
        "route_id": new.id,
        # What the proposal needs. The model never sees these.
        "shipment_id": trip.id,
        "truck_id": trip.truck_id,
        "from_route_id": trip.route_id,
        "exit_progress_m": exit_m,
        "destination_id": target.id,
    }


async def _km_in_hazards(ctx: ToolContext, route_id: int, road: Any) -> int:
    inside = func.ST_Length(func.geography(func.ST_Intersection(road, Hazard.geom)))
    metres = await ctx.session.scalar(
        select(func.coalesce(func.sum(inside), 0.0))
        .select_from(Route)
        .join(Hazard, func.ST_Intersects(road, Hazard.geom))
        .where(Route.id == route_id, active_hazards(ctx.company_id, ctx.sim_time))
    )
    return round((metres or 0) / 1000)


async def _join_roads(ctx: ToolContext, old_id: int, exit_m: float, leg: Route) -> Route:
    """The old road up to the exit, then the new leg. The metres already driven stay valid."""
    old, new_leg = aliased(Route), aliased(Route)
    exit_at = func.ST_LineLocatePoint(old.geom, point_at(old.geom, exit_m / old.length_m))
    line = func.ST_MakeLine(func.ST_LineSubstring(old.geom, 0.0, exit_at), new_leg.geom)
    key = f"reroute:{old_id}:{exit_m:.0f}:{leg.id}"
    await ctx.session.execute(
        insert(Route)
        .from_select(
            ["cache_key", "provider", "geom", "length_m", "duration_s"],
            select(
                literal(key),
                literal(ctx.router.provider),
                line,
                func.ST_Length(func.geography(line)),
                old.duration_s * exit_m / old.length_m + new_leg.duration_s,
            )
            .select_from(old)
            .join(new_leg, new_leg.id == leg.id)
            .where(old.id == old_id),
        )
        .on_conflict_do_nothing(index_elements=[Route.cache_key])
    )
    return (await ctx.session.scalars(select(Route).where(Route.cache_key == key))).one()


async def draft_transfer_order(ctx: ToolContext, args: DraftArgs) -> Proposed:
    """Save the plan as a proposal and stop: a person decides now."""
    number = args.plan.removeprefix("a_")
    plan = None
    if number.isdecimal():
        # Only plans of this conversation: an id from another company must not work.
        thread_id = select(Run.thread_id).where(Run.id == ctx.run_id).scalar_subquery()
        plan = await ctx.session.scalar(
            select(Artifact)
            .join(Run, Run.id == Artifact.run_id)
            .join(Thread, Thread.id == Run.thread_id)
            .where(
                Artifact.id == int(number),
                Artifact.type == "reroute_plan",
                Run.thread_id == thread_id,
                Thread.company_id == ctx.company_id,
            )
        )
    if plan is None:
        raise ToolError(f"{args.plan!r} is not a reroute plan. Call plan_reroute first.")

    rows = plan.data["rows"]
    pallets = sum(row["pallets"] for row in rows)
    destination_id = rows[0]["destination_id"]
    free = await ctx.session.scalar(
        select(Warehouse.capacity_pallets - Warehouse.reserved_pallets).where(
            Warehouse.id == destination_id
        )
    )
    # Only to help the model early. The real check happens at approval, under a lock.
    if free is None or pallets > free:
        raise ToolError(f"The plan has {pallets} pallets, the warehouse has room for {free}.")

    created = await ctx.session.scalar(
        insert(Proposal)
        .values(
            company_id=ctx.company_id,
            run_id=ctx.run_id,
            tool_call_id=ctx.tool_call_id,
            destination_id=destination_id,
            pallets=pallets,
            status="pending",
            created_at=ctx.sim_time,
            expires_at=ctx.sim_time + EXPIRES_AFTER,
        )
        .on_conflict_do_nothing(index_elements=[Proposal.run_id, Proposal.tool_call_id])
        .returning(Proposal.id)
    )
    if created is None:  # this call was already done before a crash
        again = select(Proposal.id).where(
            Proposal.run_id == ctx.run_id, Proposal.tool_call_id == ctx.tool_call_id
        )
        return Proposed((await ctx.session.scalars(again)).one())
    keys = ("truck_id", "shipment_id", "from_route_id", "exit_progress_m", "pallets",
            "storm_km_old", "storm_km_new")  # fmt: skip
    ctx.session.add_all(
        ProposalLine(proposal_id=created, to_route_id=row["route_id"], **{k: row[k] for k in keys})
        for row in rows
    )
    await ctx.session.flush()
    return Proposed(created)


async def approve_transfer_order(ctx: ToolContext, args: ApproveArgs) -> str:
    """Never approves, not even for a manager (ADR 0033).

    Text inside our data could tell the model to call this. So the result only points at the
    button: the decision must come from a person, outside the conversation.
    """
    waiting = (
        select(Proposal.id, Proposal.pallets, Warehouse.code)
        .join(Warehouse, Warehouse.id == Proposal.destination_id)
        .where(Proposal.company_id == ctx.company_id, Proposal.status == "pending")
        .order_by(Proposal.id)
    )
    found = {
        id_: f"proposal {id_} ({pallets} pallets to {code})"
        for id_, pallets, code in await ctx.session.execute(waiting)
    }
    if args.proposal_id is not None and args.proposal_id not in found:
        raise ToolError(
            f"Proposal {args.proposal_id} is not waiting for a decision. "
            f"Waiting: {', '.join(found.values()) or 'nothing'}."
        )
    if not found:
        return "No transfer order is waiting for a decision."
    chosen = found.values() if args.proposal_id is None else [found[args.proposal_id]]
    return (
        f"Waiting for a decision: {', '.join(chosen)}. NOT approved: you cannot approve for the "
        "user. Ask them to press Approve on its card, under 'Waiting for a decision'."
    )


def reroute_tools() -> list[Tool[Any]]:
    return [
        Tool(
            "plan_reroute",
            "Calculate new roads for shipments that are on the road, to another warehouse. "
            "Changes nothing. Leave out shipments that already go there.",
            PlanArgs,
            plan_reroute,
            "dispatcher",
        ),
        Tool(
            "draft_transfer_order",
            "Propose a plan from plan_reroute. A person must approve it before any truck turns. "
            "The result is their decision.",
            DraftArgs,
            draft_transfer_order,
            "dispatcher",
        ),
        Tool(
            "approve_transfer_order",
            "Use it when the user asks you to approve a transfer order. Only for managers.",
            ApproveArgs,
            approve_transfer_order,
            "manager",
        ),
    ]
