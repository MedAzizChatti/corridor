"""A person decides about a proposal, and the run that made it continues (ADR 0010).

Every function works inside the caller's transaction and never commits: the decision, the
change in the world and the restarted run are saved together or not at all.
"""

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Proposal, Run, RunStep, SimState


class AlreadyDecided(Exception):
    """Someone else was faster, or the button was clicked twice."""


async def reject(session: AsyncSession, proposal_id: int, by: str, reason: str) -> None:
    now = select(SimState.sim_time).where(SimState.company_id == Proposal.company_id)
    proposal = await session.scalar(
        update(Proposal)
        .where(Proposal.id == proposal_id, Proposal.status == "pending")
        .values(status="rejected", decided_by=by, reason=reason, decided_at=now.scalar_subquery())
        .returning(Proposal)
        .execution_options(synchronize_session=False, populate_existing=True)
    )
    if proposal is None:
        raise AlreadyDecided
    why = f" Their reason: {reason}" if reason else ""
    await continue_run(
        session, proposal, f"REJECTED by a person. Nothing was changed.{why} Do not propose the "
        "same plan again. Ask what they prefer if it is not clear."
    )  # fmt: skip


async def continue_run(session: AsyncSession, proposal: Proposal, result: str) -> None:
    """Give the decision to the agent as the result of its tool call, and wake the run up."""
    call_id = proposal.tool_call_id.split(":", 1)[1]  # stored as "<reply>:<the model's id>"
    last = await session.scalar(
        select(func.max(RunStep.seq)).where(RunStep.run_id == proposal.run_id)
    )
    session.add(
        RunStep(
            run_id=proposal.run_id,
            seq=(last or 0) + 1,
            kind="approval",
            tool_name="draft_transfer_order",
            message={"role": "tool", "tool_call_id": call_id, "content": result},
        )
    )
    await session.execute(
        update(Run)
        .where(Run.id == proposal.run_id, Run.status == "awaiting_approval")
        .values(status="running")
        .execution_options(synchronize_session=False)
    )
    await session.flush()
