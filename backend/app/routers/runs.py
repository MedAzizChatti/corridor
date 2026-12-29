"""Ask the agent, and follow it while it works."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, StringConstraints
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.llm import Message, OpenAIModel, make_client
from app.agent.service import SessionFactory, create_run, execute_run
from app.db import SessionLocal
from app.models import Artifact, Company, Run, RunStep, SimState, Thread
from app.routers.sim import KEEPALIVE_S, POLL_S, Db, Slug
from app.settings import get_settings

log = logging.getLogger(__name__)
router = APIRouter(prefix="/runs")

Launcher = Callable[[int, list[Message]], None]

# asyncio keeps only weak references to tasks: without this set, a run could be
# garbage-collected in the middle of its work.
_running: set[asyncio.Task[None]] = set()


def get_sessions() -> SessionFactory:
    return SessionLocal


def get_launcher() -> Launcher:
    """How a run is started. Tests replace it."""
    settings = get_settings()
    if not settings.llm_model:
        raise HTTPException(503, "The agent is off: set LLM_MODEL and LLM_API_KEY in .env")

    def launch(run_id: int, messages: list[Message]) -> None:
        task = asyncio.create_task(_work(run_id, messages))
        _running.add(task)
        task.add_done_callback(_running.discard)

    return launch


async def _work(run_id: int, messages: list[Message]) -> None:
    settings = get_settings()
    try:
        # Ollama needs no key, but the SDK refuses an empty one.
        async with make_client(settings.llm_base_url, settings.llm_api_key or "none") as client:
            model = OpenAIModel(client, settings.llm_model)
            await execute_run(SessionLocal, run_id, messages, model)
    except Exception:  # nobody awaits this task, so an error here would be silent
        log.exception("run %s stopped", run_id)


class Question(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    thread_id: int | None = None  # None starts a new conversation


class RunCreated(BaseModel):
    id: int
    thread_id: int


class ArtifactOut(BaseModel):
    id: str
    type: str
    summary: str
    data: dict[str, Any]
    sim_time: datetime


class RunOut(BaseModel):
    id: int
    thread_id: int
    status: str
    answer: str | None
    error: str | None
    views: list[dict[str, Any]]
    artifacts: list[ArtifactOut]


@router.post("", status_code=202)
async def ask(
    question: Question, db: Db, slug: Slug, launch: Annotated[Launcher, Depends(get_launcher)]
) -> RunCreated:
    world = (
        await db.execute(
            select(Company, SimState)
            .join(SimState, SimState.company_id == Company.id)
            .where(Company.slug == slug)
        )
    ).one_or_none()
    if world is None:
        raise HTTPException(404, f"no world '{slug}': build it first")
    company, state = world
    if question.thread_id is None:
        thread = Thread(company_id=company.id)
        db.add(thread)
        await db.flush()
    else:
        thread = await db.scalar(
            select(Thread).where(Thread.id == question.thread_id, Thread.company_id == company.id)
        )
        if thread is None:
            raise HTTPException(404, "no such conversation")
    run, messages = await create_run(db, company, state, thread, question.message)
    launch(run.id, messages)
    return RunCreated(id=run.id, thread_id=thread.id)


async def own_run(run_id: int, db: Db, slug: Slug) -> Run:
    """404, not 403: do not tell a stranger that the run exists."""
    run = await db.scalar(
        select(Run)
        .join(Thread, Thread.id == Run.thread_id)
        .join(Company, Company.id == Thread.company_id)
        .where(Run.id == run_id, Company.slug == slug)
    )
    if run is None:
        raise HTTPException(404, "no such run")
    return run


OwnRun = Annotated[Run, Depends(own_run)]


async def load_run(session: AsyncSession, run: Run) -> RunOut:
    # Its own artifacts, plus earlier ones that its views show again.
    shown = {int(ref.removeprefix("a_")) for view in run.views or [] for ref in view["artifacts"]}
    artifacts = await session.scalars(
        select(Artifact)
        .where(or_(Artifact.run_id == run.id, Artifact.id.in_(shown)))
        .order_by(Artifact.id)
    )
    return RunOut(
        id=run.id,
        thread_id=run.thread_id,
        status=run.status,
        answer=run.answer,
        error=run.error,
        views=run.views or [],
        artifacts=[
            ArtifactOut(id=a.ref, type=a.type, summary=a.summary, data=a.data, sim_time=a.sim_time)
            for a in artifacts
        ],
    )


@router.get("/{run_id}")
async def read_run(run: OwnRun, db: Db) -> RunOut:
    return await load_run(db, run)


async def run_events(sessions: SessionFactory, run_id: int, after: int) -> AsyncIterator[str]:
    """One `step` event per saved step, then one `done` event. The table is the replay buffer."""
    quiet_s = 0.0
    while True:
        async with sessions() as session:
            # Read the run BEFORE its steps: if it is finished here, no step can come later.
            run = await session.get_one(Run, run_id, populate_existing=True)
            steps = (
                await session.scalars(
                    select(RunStep)
                    .where(RunStep.run_id == run_id, RunStep.id > after)
                    .order_by(RunStep.id)
                )
            ).all()
            done = None if run.status == "running" else await load_run(session, run)
        for step in steps:
            data = {
                "kind": step.kind,
                "tool_name": step.tool_name,
                "failed": step.error is not None,
            }
            yield f"id: {step.id}\nevent: step\ndata: {json.dumps(data)}\n\n"
            after = step.id
            quiet_s = 0.0
        if done is not None:
            yield f"event: done\ndata: {done.model_dump_json()}\n\n"
            return
        if quiet_s >= KEEPALIVE_S:
            yield ": keepalive\n\n"
            quiet_s = 0.0
        await asyncio.sleep(POLL_S)
        quiet_s += POLL_S


@router.get("/{run_id}/stream")
async def stream(
    run: OwnRun,
    sessions: Annotated[SessionFactory, Depends(get_sessions)],
    last_event_id: Annotated[int, Header()] = 0,  # the browser sends it when it reconnects
) -> StreamingResponse:
    return StreamingResponse(
        run_events(sessions, run.id, last_event_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )
