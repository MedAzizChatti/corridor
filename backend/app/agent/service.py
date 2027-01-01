"""One user question: save it, build what the model sees, run the agent until it stops."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.context import MAX_TURNS, ArtifactRef, Turn, WorldHeader, build_messages
from app.agent.harness import run_agent
from app.agent.llm import Message, Model
from app.agent.registry import ToolContext, ToolRegistry
from app.agent.reports import report_tools
from app.agent.reroute import reroute_tools
from app.agent.tools import read_tools
from app.auth import Actor
from app.models import Artifact, Company, Run, SimState, Thread, User
from app.world.routing import Router

REGISTRY = ToolRegistry([*read_tools(), *report_tools(), *reroute_tools()])

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


async def create_run(session: AsyncSession, state: SimState, thread: Thread, question: str) -> Run:
    """Save the question as a running run."""
    run = Run(thread_id=thread.id, user_message=question, sim_time=state.sim_time)
    session.add(run)
    await session.commit()
    return run


async def execute_run(sessions: SessionFactory, run_id: int, model: Model, router: Router) -> None:
    """Start or continue a run. All it needs is in the database, so any process can do it.

    It has its own session: the request that started it is long gone.
    """
    async with sessions() as session:
        run = await session.get_one(Run, run_id, populate_existing=True)
        if run.status != "running":
            return
        start = await first_messages(session, run)
        thread = await session.get_one(Thread, run.thread_id)
        # Tools see the world as it is now, which can be long after the question.
        now = (
            await session.scalars(
                select(SimState.sim_time).where(SimState.company_id == thread.company_id)
            )
        ).one()
        actor = await actor_of(session, thread)
        await session.commit()  # do not hold a connection during the first model call
        ctx = ToolContext(session, thread.company_id, run_id, now, router, actor)
        await run_agent(run, model, REGISTRY, start, ctx)


async def actor_of(session: AsyncSession, thread: Thread) -> Actor:
    """The person who asked, with the role they have now."""
    user = None
    if thread.user_id is not None:
        user = await session.get(User, thread.user_id, populate_existing=True)
    return Actor(user.username, user.role) if user else Actor("nobody", "dispatcher")


async def first_messages(session: AsyncSession, run: Run) -> list[Message]:
    """What the model saw before its first step. The same every time it is rebuilt."""
    thread = await session.get_one(Thread, run.thread_id)
    company = await session.get_one(Company, thread.company_id)
    actor = await actor_of(session, thread)
    world = WorldHeader(
        company.name, run.sim_time, company.timezone, company.display_units, actor.role
    )
    return build_messages(world, await _past_turns(session, run), run.user_message)


async def _past_turns(session: AsyncSession, before: Run) -> list[Turn]:
    runs = (
        await session.scalars(
            select(Run)
            .where(
                Run.thread_id == before.thread_id,
                Run.id < before.id,
                Run.status == "completed",
            )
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
