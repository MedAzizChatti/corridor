"""One user question: save it, build what the model sees, run the agent."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.context import MAX_TURNS, ArtifactRef, Turn, WorldHeader, build_messages
from app.agent.harness import run_agent
from app.agent.llm import Message, Model
from app.agent.registry import ToolContext
from app.agent.tools import build_registry
from app.models import Artifact, Company, Run, SimState, Thread

REGISTRY = build_registry()

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


async def create_run(
    session: AsyncSession, company: Company, state: SimState, thread: Thread, question: str
) -> tuple[Run, list[Message]]:
    """Save the question as a running run. Returns it with the messages for the first call."""
    world = WorldHeader(company.name, state.sim_time, company.timezone, company.display_units)
    messages = build_messages(world, await _past_turns(session, thread.id), question)
    run = Run(thread_id=thread.id, user_message=question, sim_time=state.sim_time)
    session.add(run)
    await session.commit()
    return run, messages


async def execute_run(
    sessions: SessionFactory, run_id: int, messages: list[Message], model: Model
) -> None:
    """Run in the background with its own session: the request that started it is long gone."""
    async with sessions() as session:
        run = await session.get_one(Run, run_id)
        thread = await session.get_one(Thread, run.thread_id)
        await session.commit()  # do not hold a connection during the first model call
        ctx = ToolContext(session, thread.company_id, run_id, run.sim_time)
        await run_agent(run, model, REGISTRY, messages, ctx)


async def _past_turns(session: AsyncSession, thread_id: int) -> list[Turn]:
    runs = (
        await session.scalars(
            select(Run)
            .where(Run.thread_id == thread_id, Run.status == "completed")
            .order_by(Run.id.desc())
            .limit(MAX_TURNS)
        )
    ).all()
    artifacts = (
        await session.scalars(
            select(Artifact)
            .where(Artifact.run_id.in_([run.id for run in runs]))
            .order_by(Artifact.id)
        )
    ).all()
    return [
        Turn(
            user=run.user_message,
            assistant=run.answer or "",
            sim_time=run.sim_time,
            artifacts=[
                ArtifactRef(a.ref, a.type, a.summary) for a in artifacts if a.run_id == run.id
            ],
        )
        for run in reversed(runs)
    ]
