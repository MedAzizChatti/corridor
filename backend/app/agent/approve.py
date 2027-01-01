"""Approve a proposal exactly once, only if the plan is still possible (ADR 0010, 0031).

`approve` is written by the developer. `turn_trucks` does the changes once it is safe.
"""

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Proposal, ProposalLine, Shipment, SimState, TransferOrder, Truck


async def approve(session: AsyncSession, proposal_id: int, by: str) -> None:
    """Claim, lock, check again, then change the world. All in the caller's transaction."""
    raise NotImplementedError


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
