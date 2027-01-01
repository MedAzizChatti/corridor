"""The Approve and Reject buttons."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints
from sqlalchemy import select

from app.agent.approve import approve
from app.agent.decisions import AlreadyDecided, reject
from app.models import Company, Proposal, Run, Thread
from app.routers.auth import CurrentUser, Manager
from app.routers.runs import Launcher, ProposalOut, get_launcher, load_proposals
from app.routers.sim import Db, Slug, company_id_of

router = APIRouter(prefix="/proposals")


@router.get("")
async def waiting_proposals(db: Db, slug: Slug) -> list[ProposalOut]:
    """Everything that waits for a decision, whoever asked for it."""
    mine = Proposal.company_id == company_id_of(slug)
    return await load_proposals(db, mine & (Proposal.status == "pending"))


async def own_proposal(proposal_id: int, db: Db, slug: Slug) -> Proposal:
    proposal = await db.scalar(
        select(Proposal)
        .join(Company, Company.id == Proposal.company_id)
        .where(Proposal.id == proposal_id, Company.slug == slug)
    )
    if proposal is None:
        raise HTTPException(404, "no such proposal")
    return proposal


OwnProposal = Annotated[Proposal, Depends(own_proposal)]
Launch = Annotated[Launcher, Depends(get_launcher)]


class Rejection(BaseModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""


class Decided(BaseModel):
    run_id: int
    status: str  # executed, rejected, stale or expired


@router.post("/{proposal_id}/approve")
async def approve_proposal(proposal: OwnProposal, user: Manager, db: Db, launch: Launch) -> Decided:
    try:
        await approve(db, proposal.id, user.username)
    except AlreadyDecided:
        raise HTTPException(409, "someone already decided about this proposal") from None
    return await _finish(db, proposal, launch)


@router.post("/{proposal_id}/reject")
async def reject_proposal(
    proposal: OwnProposal, rejection: Rejection, user: CurrentUser, db: Db, launch: Launch
) -> Decided:
    asked_by = await db.scalar(
        select(Thread.user_id)
        .join(Run, Run.thread_id == Thread.id)
        .where(Run.id == proposal.run_id)
    )
    if user.role != "manager" and user.id != asked_by:  # you may withdraw your own proposal
        raise HTTPException(403, "only a manager can reject the proposal of someone else")
    try:
        await reject(db, proposal.id, user.username, rejection.reason)
    except AlreadyDecided:
        raise HTTPException(409, "someone already decided about this proposal") from None
    return await _finish(db, proposal, launch)


async def _finish(db: Db, proposal: Proposal, launch: Launcher) -> Decided:
    await db.commit()
    await db.refresh(proposal)
    launch(proposal.run_id)  # after the commit: the run must see the decision
    return Decided(run_id=proposal.run_id, status=proposal.status)
