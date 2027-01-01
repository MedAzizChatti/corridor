"""Ask the agent, and follow it while it works."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import StreamingResponse
from httpx import AsyncClient
from pydantic import BaseModel, StringConstraints
from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.agent.llm import open_model
from app.agent.reroute import EXIT_AHEAD
from app.agent.service import SessionFactory, create_run, execute_run
from app.db import SessionLocal, engine
from app.models import (
    Artifact,
    Company,
    Proposal,
    ProposalLine,
    Run,
    RunStep,
    Shipment,
    SimState,
    Thread,
    TransferOrder,
    Truck,
    User,
    Warehouse,
)
from app.routers.auth import CurrentUser
from app.routers.sim import KEEPALIVE_S, POLL_S, Db, Slug
from app.settings import get_settings
from app.world.routing import OsrmRouter

log = logging.getLogger(__name__)
router = APIRouter(prefix="/runs")

Launcher = Callable[[int], None]

WAITING_POLL_S = 1.0  # a person needs seconds or minutes, not milliseconds
RUN_LOCK = 21_0024  # the first half of the lock key; the run id is the second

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

    def launch(run_id: int) -> None:
        task = asyncio.create_task(_work(run_id))
        _running.add(task)
        task.add_done_callback(_running.discard)

    return launch


async def _work(run_id: int) -> None:
    settings = get_settings()
    # Every asyncio task has its own copy of the context, so two runs never mix their ids.
    structlog.contextvars.bind_contextvars(run_id=run_id)
    try:
        # One process at a time per run. PostgreSQL frees the lock if this process dies.
        async with engine.connect() as lock, open_model(settings) as model, AsyncClient() as web:
            await lock.execute(select(func.pg_advisory_xact_lock(RUN_LOCK, run_id)))
            await execute_run(SessionLocal, run_id, model, OsrmRouter(web, settings.osrm_url))
    except Exception:  # nobody awaits this task, so an error here would be silent
        log.exception("run %s stopped", run_id)


async def resume_interrupted(slug: str) -> None:
    """At startup: continue the runs that a stopped process left behind.

    If another process is still working on one, `_work` waits for its lock, finds the run
    finished, and does nothing.
    """
    async with SessionLocal() as session:
        left = await session.scalars(
            select(Run.id)
            .join(Thread, Thread.id == Run.thread_id)
            .join(Company, Company.id == Thread.company_id)
            .where(Run.status == "running", Company.slug == slug)
        )
        run_ids = list(left)
    if run_ids and get_settings().llm_model:
        log.info("continuing %s interrupted runs", len(run_ids))
        launch = get_launcher()
        for run_id in run_ids:
            launch(run_id)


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


class ProposalLineOut(BaseModel):
    shipment: str
    truck: str
    pallets: int
    old_destination: str
    route_id: int
    passed_exit: bool
    storm_km_old: int | None
    storm_km_new: int | None


class ProposalOut(BaseModel):
    id: int
    run_id: int
    asked_by: str | None
    status: str
    destination: str
    pallets: int
    exit_by: datetime
    decided_by: str | None
    reason: str | None
    transfer_order: str | None
    lines: list[ProposalLineOut]


class RunOut(BaseModel):
    id: int
    thread_id: int
    status: str
    answer: str | None
    error: str | None
    views: list[dict[str, Any]]
    artifacts: list[ArtifactOut]
    proposals: list[ProposalOut]  # more than one when a stale plan was made again


@router.post("", status_code=202)
async def ask(
    question: Question,
    db: Db,
    slug: Slug,
    user: CurrentUser,
    launch: Annotated[Launcher, Depends(get_launcher)],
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
        thread = Thread(company_id=company.id, user_id=user.id)
        db.add(thread)
        await db.flush()
    else:
        thread = await db.scalar(
            select(Thread).where(
                Thread.id == question.thread_id,
                Thread.company_id == company.id,
                Thread.user_id == user.id,
            )
        )
        if thread is None:
            raise HTTPException(404, "no such conversation")
        busy = await db.scalar(
            select(Run.status).where(
                Run.thread_id == thread.id, Run.status.in_(["running", "awaiting_approval"])
            )
        )
        if busy is not None:
            raise HTTPException(409, "Decide about the proposal first, or wait for the answer.")
    run = await create_run(db, state, thread, question.message)
    launch(run.id)
    return RunCreated(id=run.id, thread_id=thread.id)


async def own_run(run_id: int, db: Db, slug: Slug, user: CurrentUser) -> Run:
    """404, not 403: do not tell a stranger that the run exists."""
    run = await db.scalar(
        select(Run)
        .join(Thread, Thread.id == Run.thread_id)
        .join(Company, Company.id == Thread.company_id)
        .where(Run.id == run_id, Company.slug == slug, Thread.user_id == user.id)
    )
    await db.commit()  # a stream must not keep this connection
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
        proposals=await load_proposals(session, Proposal.run_id == run.id),
    )


async def load_proposals(
    session: AsyncSession, condition: ColumnElement[bool]
) -> list[ProposalOut]:
    destination, planned_to = aliased(Warehouse), aliased(Warehouse)
    proposals = await session.execute(
        select(Proposal, destination.code, TransferOrder, User.username)
        .join(destination, destination.id == Proposal.destination_id)
        .outerjoin(TransferOrder, TransferOrder.proposal_id == Proposal.id)
        .join(Run, Run.id == Proposal.run_id)
        .join(Thread, Thread.id == Run.thread_id)
        .outerjoin(User, User.id == Thread.user_id)
        .where(condition)
        .order_by(Proposal.id)
    )
    lines = (
        await session.execute(
            select(
                ProposalLine.proposal_id,
                Shipment.code.label("shipment"),
                Truck.code.label("truck"),
                ProposalLine.pallets,
                planned_to.code.label("old_destination"),
                ProposalLine.to_route_id.label("route_id"),
                (Truck.progress_m > ProposalLine.exit_progress_m).label("passed_exit"),
                ProposalLine.storm_km_old,
                ProposalLine.storm_km_new,
            )
            .join(Proposal, Proposal.id == ProposalLine.proposal_id)
            .join(Shipment, Shipment.id == ProposalLine.shipment_id)
            .join(planned_to, planned_to.id == Shipment.destination_warehouse_id)
            .join(Truck, Truck.id == ProposalLine.truck_id)
            .where(condition)
            .order_by(Shipment.code)
        )
    ).all()
    return [
        ProposalOut(
            id=p.id,
            run_id=p.run_id,
            asked_by=asked_by,
            status=p.status,
            destination=code,
            pallets=p.pallets,
            exit_by=p.created_at + EXIT_AHEAD,
            decided_by=p.decided_by,
            reason=p.reason,
            transfer_order=order.code if order else None,
            lines=[
                ProposalLineOut.model_validate(line, from_attributes=True)
                for line in lines
                if line.proposal_id == p.id
            ],
        )
        for p, code, order, asked_by in proposals
    ]


@router.get("/{run_id}")
async def read_run(run: OwnRun, db: Db) -> RunOut:
    return await load_run(db, run)


async def run_events(sessions: SessionFactory, run_id: int, after: int) -> AsyncIterator[str]:
    """One `step` event per saved step, then one `done` event. The table is the replay buffer.

    While a proposal waits, the stream stays open: a `waiting` event shows it, and the steps
    after the decision follow, whoever made it.
    """
    quiet_s = 0.0
    shown: int | None = None  # the proposal of the last `waiting` event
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
            now = None if run.status == "running" else await load_run(session, run)
        for step in steps:
            data = {
                "kind": step.kind,
                "tool_name": step.tool_name,
                "failed": step.error is not None,
            }
            yield f"id: {step.id}\nevent: step\ndata: {json.dumps(data)}\n\n"
            after = step.id
            quiet_s = 0.0
        if now is not None and now.status != "awaiting_approval":
            yield f"event: done\ndata: {now.model_dump_json()}\n\n"
            return
        if now is not None and now.proposals[-1].id != shown:
            yield f"event: waiting\ndata: {now.model_dump_json()}\n\n"
            shown = now.proposals[-1].id
        if quiet_s >= KEEPALIVE_S:
            yield ": keepalive\n\n"
            quiet_s = 0.0
        pause = POLL_S if now is None else WAITING_POLL_S
        await asyncio.sleep(pause)
        quiet_s += pause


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
