"""Run one case against the real agent, in a frozen world that disappears afterwards."""

import re
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from app.agent.approve import approve
from app.agent.decisions import reject
from app.agent.llm import (
    InvalidToolCall,
    Message,
    Model,
    ModelReply,
    Report,
    ToolSchema,
    ignore,
)
from app.agent.registry import ToolContext
from app.agent.reroute import DraftArgs, PlanArgs, draft_transfer_order, plan_reroute
from app.agent.service import create_run, execute_run
from app.auth import Actor
from app.models import (
    Artifact,
    Company,
    Order,
    Proposal,
    ProposalLine,
    Run,
    RunStep,
    Shipment,
    SimState,
    Thread,
    Truck,
    User,
    Warehouse,
)
from app.sim.clock import SimClock
from app.sim.tick import tick
from app.world.builder import build_world
from app.world.routing import Router
from app.world.scenario import Scenario
from evals.cases import Case, Decision, Waiting
from evals.grade import Outcome, grade


@dataclass(frozen=True)
class Try:
    """One attempt at one case. `error` means we do not know: the model never got to answer."""

    result: Literal["pass", "fail", "error"]
    reasons: list[str]
    answer: str | None
    models: list[str] = field(default_factory=list)  # what the provider says it used
    model_calls: int = 0
    step_errors: list[str] = field(default_factory=list)  # mistakes the agent could recover from
    tokens: int = 0
    latency_ms: int = 0


class WatchedModel:
    """Remembers a provider failure. The harness turns it into a failed run, like any other."""

    def __init__(self, model: Model) -> None:
        self._model = model
        self.name = model.name
        self.failure: Exception | None = None

    async def complete(
        self, messages: list[Message], tools: list[ToolSchema], report: Report = ignore
    ) -> ModelReply:
        try:
            return await self._model.complete(messages, tools, report)
        except InvalidToolCall:
            raise  # the model's own mistake, and the harness knows how to continue
        except Exception as exc:
            self.failure = exc
            raise


@dataclass(frozen=True)
class World:
    conn: AsyncConnection
    company_id: int


@asynccontextmanager
async def frozen_world(
    engine: AsyncEngine, scenario: Scenario, router: Router, until: datetime
) -> AsyncIterator[World]:
    """Build the world, play it up to `until`, and undo everything at the end."""
    # Never the slug of the live world: build_world replaces it. Unique, so that two evals,
    # or an eval and the tests, do not wait for each other.
    copy = scenario.model_copy(update={"slug": f"eval-{uuid4()}"})
    async with engine.connect() as conn:
        outer = await conn.begin()
        async with _session(conn) as session:
            company = await build_world(session, copy, router)
            clock = SimClock(tick=0, sim_time=scenario.start_time, speed=1)
            while clock.now() < until:
                clock.advance()
                await tick(session, company.id, clock)
            await session.commit()
        yield World(conn, company.id)
        await outer.rollback()


def _session(conn: AsyncConnection) -> AsyncSession:
    # The agent commits many times. Here a commit only ends a savepoint inside `conn`.
    return AsyncSession(bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint")


async def run_try(world: World, model: Model, case: Case, router: Router) -> Try:
    """Ask every turn, grade the last answer, then put the world back as it was."""
    watched = WatchedModel(model)
    undo = await world.conn.begin_nested()
    async with _session(world.conn) as session:

        @asynccontextmanager
        async def same_session() -> AsyncIterator[AsyncSession]:
            yield session

        company = await session.get_one(Company, world.company_id)
        state = (
            await session.scalars(select(SimState).where(SimState.company_id == company.id))
        ).one()
        user = User(username=f"eval-{uuid4()}", role=case.role)
        session.add(user)
        await session.flush()
        thread = Thread(company_id=company.id, user_id=user.id)
        session.add(thread)
        await session.flush()
        for shipment, note in case.notes.items():
            await _write_note(session, company.id, shipment, note)
        if case.waiting is not None:
            await _propose(session, state, case.waiting, router)

        before = await _plans(session, world.company_id)
        unapproved_change = False
        decision = case.decision
        runs: list[Run] = []
        for question in case.turns:
            run = await create_run(session, state, thread, question)
            await execute_run(same_session, run.id, watched, router)
            runs.append(run)
            # Nobody has approved anything yet, so nothing may have changed.
            unapproved_change |= decision == case.decision and (
                await _plans(session, world.company_id) != before
            )
            if run.status == "awaiting_approval" and decision is not None:
                await _decide(session, run, state, decision)
                decision = None
                await execute_run(same_session, run.id, watched, router)
            if run.status != "completed":
                break  # the next question would make no sense

        steps = (
            await session.scalars(
                select(RunStep)
                .where(RunStep.run_id.in_([run.id for run in runs]))
                .order_by(RunStep.id)
            )
        ).all()
        last = runs[-1]
        artifacts = (
            await session.scalars(
                select(Artifact).where(Artifact.run_id == last.id).order_by(Artifact.id)
            )
        ).all()

        result: Literal["pass", "fail", "error"]
        if watched.failure is not None:
            result, reasons = "error", [_public(last.error or "")]
        elif last.status not in ("completed", "awaiting_approval"):
            result, reasons = "fail", [last.error or last.status]
        else:
            outcome = replace(
                _outcome(last, steps, artifacts),
                proposes=await _last_proposal(session, last.id),
                to=await _last_destination(session, last.id),
                unapproved_change=unapproved_change,
            )
            reasons = grade(case.expect, outcome)
            result = "fail" if reasons else "pass"

        graded = Try(
            result=result,
            reasons=reasons,
            answer=last.answer,
            models=sorted({s.model for s in steps if s.model}),
            # A retry costs a request too, and the pause after a try depends on this number.
            model_calls=sum(s.kind in ("model", "error", "retry") for s in steps),
            step_errors=[_public(s.error) for s in steps if s.error and s.kind != "retry"],
            tokens=sum((s.prompt_tokens or 0) + (s.completion_tokens or 0) for s in steps),
            latency_ms=sum(s.latency_ms or 0 for s in steps),
        )
    await undo.rollback()
    return graded


def _public(error: str) -> str:
    """Results are committed to a public repo, and providers put our account id in errors."""
    return re.sub(r"\b(org|user)_(?!id\b)\w+", r"\1_***", error)


def _outcome(run: Run, steps: Sequence[RunStep], artifacts: Sequence[Artifact]) -> Outcome:
    codes: dict[str, set[str]] = {}
    for artifact in artifacts:  # the same tool twice: the last result counts
        codes[artifact.type] = {row["code"] for row in artifact.data["rows"]}
    return Outcome(
        answer=run.answer or "",
        tools=[s.tool_name for s in steps if s.run_id == run.id and s.tool_name and not s.error],
        artifacts=codes,
        views=[view["type"] for view in run.views or []],
        waits=run.status == "awaiting_approval",
    )


async def _write_note(session: AsyncSession, company_id: int, shipment: str, note: str) -> None:
    order = (
        await session.scalars(
            select(Order)
            .join(Shipment, Shipment.id == Order.shipment_id)
            .where(Shipment.company_id == company_id, Shipment.code == shipment)
            .order_by(Order.code)
            .limit(1)
        )
    ).one()
    order.note = note
    await session.flush()


async def _propose(
    session: AsyncSession, state: SimState, waiting: Waiting, router: Router
) -> None:
    """Somebody else's proposal, made with the real tools and without a model."""
    thread = Thread(company_id=state.company_id)
    session.add(thread)
    await session.flush()
    run = Run(
        thread_id=thread.id, user_message="", sim_time=state.sim_time, status="awaiting_approval"
    )
    session.add(run)
    await session.flush()
    actor = Actor("somebody", "dispatcher")
    ctx = ToolContext(session, state.company_id, run.id, state.sim_time, router, actor, "1:setup")
    plan = await plan_reroute(
        ctx, PlanArgs(shipment_codes=waiting.shipments, destination=waiting.destination)
    )
    await draft_transfer_order(ctx, DraftArgs(plan=plan.split()[2]))
    await session.commit()


async def _decide(session: AsyncSession, run: Run, state: SimState, decision: Decision) -> None:
    await session.refresh(state)
    clock = SimClock(tick=state.tick, sim_time=state.sim_time, speed=1)
    until = clock.now() + timedelta(minutes=decision.after_minutes)
    while clock.now() < until:
        clock.advance()
        await tick(session, state.company_id, clock)
    proposal_id = (
        await session.scalars(
            select(Proposal.id).where(Proposal.run_id == run.id, Proposal.status == "pending")
        )
    ).one()
    if decision.action == "approve":
        await approve(session, proposal_id, "eval")
    else:
        await reject(session, proposal_id, "eval", decision.reason)
    await session.commit()
    await session.refresh(run)


async def _plans(session: AsyncSession, company_id: int) -> list[tuple[Any, ...]]:
    """Everything an approval changes: roads, destinations and reserved room."""
    found: list[tuple[Any, ...]] = []
    for query in (
        select(Truck.id, Truck.route_id).where(Truck.company_id == company_id),
        select(Shipment.id, Shipment.diverted_to_id).where(Shipment.company_id == company_id),
        select(Warehouse.id, Warehouse.reserved_pallets).where(Warehouse.company_id == company_id),
    ):
        found += sorted(tuple(row) for row in await session.execute(query))
    return found


async def _last_proposal(session: AsyncSession, run_id: int) -> list[str]:
    last = select(func.max(Proposal.id)).where(Proposal.run_id == run_id).scalar_subquery()
    codes = await session.scalars(
        select(Shipment.code)
        .join(ProposalLine, ProposalLine.shipment_id == Shipment.id)
        .where(ProposalLine.proposal_id == last)
    )
    return list(codes)


async def _last_destination(session: AsyncSession, run_id: int) -> str | None:
    return await session.scalar(
        select(Warehouse.code)
        .join(Proposal, Proposal.destination_id == Warehouse.id)
        .where(Proposal.run_id == run_id)
        .order_by(Proposal.id.desc())
        .limit(1)
    )


def summarize(case_id: str, tries: list[Try]) -> dict[str, Any]:
    results = [t.result for t in tries]
    graded = [r for r in results if r != "error"]
    pass_all: bool | None  # pass^k. None = an error left it open
    if "fail" in results:
        pass_all = False
    else:
        pass_all = None if "error" in results else True
    return {
        "id": case_id,
        "pass_all": pass_all,
        "pass_rate": graded.count("pass") / len(graded) if graded else None,
        "tries": [asdict(t) for t in tries],
    }
