"""Run one case against the real agent, in a frozen world that disappears afterwards."""

import re
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Literal
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from app.agent.llm import InvalidToolCall, Message, Model, ModelReply, ToolSchema
from app.agent.service import create_run, execute_run
from app.models import Artifact, Company, Run, RunStep, SimState, Thread
from app.sim.clock import SimClock
from app.sim.tick import tick
from app.world.builder import build_world
from app.world.routing import Router
from app.world.scenario import Scenario
from evals.cases import Case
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
        self.failure: Exception | None = None

    async def complete(self, messages: list[Message], tools: list[ToolSchema]) -> ModelReply:
        try:
            return await self._model.complete(messages, tools)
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


async def run_try(world: World, model: Model, case: Case) -> Try:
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
        thread = Thread(company_id=company.id)
        session.add(thread)
        await session.flush()

        runs: list[Run] = []
        for question in case.turns:
            run, messages = await create_run(session, company, state, thread, question)
            await execute_run(same_session, run.id, messages, watched)
            runs.append(run)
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
        elif last.status != "completed":
            result, reasons = "fail", [last.error or last.status]
        else:
            reasons = grade(case.expect, _outcome(last, steps, artifacts))
            result = "fail" if reasons else "pass"

        graded = Try(
            result=result,
            reasons=reasons,
            answer=last.answer,
            models=sorted({s.model for s in steps if s.model}),
            model_calls=sum(s.kind in ("model", "error") for s in steps),
            step_errors=[_public(s.error) for s in steps if s.error],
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
