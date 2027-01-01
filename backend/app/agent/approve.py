"""Approve a proposal exactly once, only if the plan is still possible (ADR 0010, 0031).

Everything happens in the caller's transaction, so it is saved together or not at all.
"""

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.decisions import AlreadyDecided, continue_run
from app.models import (
    Proposal,
    ProposalLine,
    Shipment,
    SimState,
    TransferOrder,
    Truck,
    Warehouse,
)


async def approve(session: AsyncSession, proposal_id: int, by: str) -> None:
    """Claim, lock, check again, then change the world. Never commits."""
    # 1. Claim. Twenty clicks wait here for the same row; the first one changes `pending`,
    #    so the other nineteen match nothing. A failed check below replaces `executed`.
    now = select(SimState.sim_time).where(SimState.company_id == Proposal.company_id)
    proposal = await session.scalar(
        update(Proposal)
        .where(Proposal.id == proposal_id, Proposal.status == "pending")
        .values(status="executed", decided_by=by, decided_at=now.scalar_subquery())
        .returning(Proposal)
        .execution_options(synchronize_session=False, populate_existing=True)
    )
    if proposal is None:
        raise AlreadyDecided
    if proposal.decided_at is not None and proposal.decided_at >= proposal.expires_at:
        return await _give_up(session, proposal, "expired", "nobody decided in time")

    # 2. Lock, then check. In the other order the simulator could move a truck in between.
    problem = await _truck_problem(session, proposal)
    # 3. Last, because a proposal with a bad truck must not reserve room.
    if problem is None and not await _reserve_room(session, proposal):
        problem = "the warehouse no longer has enough room"
    if problem is not None:
        return await _give_up(session, proposal, "stale", problem)

    order = await turn_trucks(session, proposal, by)
    await continue_run(
        session, proposal, f"APPROVED by a person. {order.code} is done: the trucks follow the "
        "new roads now."
    )  # fmt: skip


async def _truck_problem(session: AsyncSession, proposal: Proposal) -> str | None:
    """Lock the trucks until the end of the transaction. Returns why the plan is impossible."""
    rows = await session.execute(
        select(
            Truck.code,
            Truck.status,
            Truck.route_id,
            Truck.progress_m,
            ProposalLine.from_route_id,
            ProposalLine.exit_progress_m,
        )
        .join(ProposalLine, ProposalLine.truck_id == Truck.id)
        .where(ProposalLine.proposal_id == proposal.id)
        .order_by(Truck.id)  # the simulator uses the same order, so nobody waits in a circle
        .with_for_update(of=Truck)
    )
    problems = []
    for truck in rows:
        if truck.status != "in_transit":
            problems.append(f"{truck.code} is no longer on the road")
        elif truck.route_id != truck.from_route_id:
            problems.append(f"{truck.code} was already rerouted")
        elif truck.progress_m > truck.exit_progress_m:
            problems.append(f"{truck.code} has passed its exit")
    return "; ".join(problems) or None


async def _reserve_room(session: AsyncSession, proposal: Proposal) -> bool:
    """The check and the change are one statement, so two proposals cannot both fit."""
    reserved = Warehouse.reserved_pallets + proposal.pallets
    found = await session.scalar(
        update(Warehouse)
        .where(Warehouse.id == proposal.destination_id, reserved <= Warehouse.capacity_pallets)
        .values(reserved_pallets=reserved)
        .returning(Warehouse.id)
        .execution_options(synchronize_session=False)
    )
    return found is not None


async def _give_up(session: AsyncSession, proposal: Proposal, status: str, reason: str) -> None:
    proposal.status, proposal.reason = status, reason
    await continue_run(
        session, proposal, f"{status.upper()}: {reason}. Nothing was changed. Plan again with the "
        "same shipments and current data."
    )  # fmt: skip


async def turn_trucks(session: AsyncSession, proposal: Proposal, by: str) -> TransferOrder:
    """Put every truck on its new road and write the transfer order.

    Only call it when the trucks are locked and checked. It checks nothing itself.
    """
    line = ProposalLine
    await session.execute(
        update(Truck)
        .where(Truck.id == line.truck_id, line.proposal_id == proposal.id)
        .values(route_id=line.to_route_id)
        .execution_options(synchronize_session=False)
    )
    await session.execute(
        update(Shipment)
        .where(Shipment.id == line.shipment_id, line.proposal_id == proposal.id)
        .values(diverted_to_id=proposal.destination_id)
        .execution_options(synchronize_session=False)
    )
    now = select(SimState.sim_time).where(SimState.company_id == proposal.company_id)
    return (
        await session.scalars(
            insert(TransferOrder)
            .values(
                company_id=proposal.company_id,
                proposal_id=proposal.id,
                approved_by=by,
                created_at=now.scalar_subquery(),
            )
            .returning(TransferOrder)
        )
    ).one()
