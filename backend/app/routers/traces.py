"""What the agent did, step by step: the data of the Run Inspector (ADR 0024)."""

from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select

from app.models import Company, Run, RunStep, Thread, User
from app.routers.auth import CurrentUser
from app.routers.sim import Db, Slug

router = APIRouter(prefix="/traces")

LATEST = 50


class RunSummary(BaseModel):
    id: int
    asked_by: str | None
    question: str
    status: str
    sim_time: datetime
    model_calls: int
    tool_calls: int
    retries: int
    tokens: int
    latency_ms: int


class ToolCallOut(BaseModel):
    name: str
    arguments: str  # as the model wrote it: it can be broken JSON


class TraceStep(BaseModel):
    seq: int
    kind: str
    model: str | None
    tool_name: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    latency_ms: int | None
    error: str | None
    text: str | None  # what the model wrote, or what the tool answered
    calls: list[ToolCallOut]
    created_at: datetime


class Trace(BaseModel):
    run: RunSummary
    answer: str | None
    error: str | None
    steps: list[TraceStep]


def _summaries(slug: str, user: User):
    """A dispatcher sees their own runs. A manager sees all: they decide about the proposals."""

    def count(kind: str):
        return func.count().filter(RunStep.kind == kind)

    tokens = func.coalesce(RunStep.prompt_tokens, 0) + func.coalesce(RunStep.completion_tokens, 0)
    query = (
        select(
            Run.id,
            User.username.label("asked_by"),
            Run.user_message.label("question"),
            Run.status,
            Run.sim_time,
            count("model").label("model_calls"),
            count("tool").label("tool_calls"),
            count("retry").label("retries"),
            func.coalesce(func.sum(tokens), 0).label("tokens"),
            func.coalesce(func.sum(RunStep.latency_ms), 0).label("latency_ms"),
        )
        .join(Thread, Thread.id == Run.thread_id)
        .join(Company, Company.id == Thread.company_id)
        .outerjoin(User, User.id == Thread.user_id)
        .outerjoin(RunStep, RunStep.run_id == Run.id)
        .where(Company.slug == slug)
        .group_by(Run.id, User.username)
    )
    return query if user.role == "manager" else query.where(Thread.user_id == user.id)


@router.get("")
async def list_runs(db: Db, slug: Slug, user: CurrentUser) -> list[RunSummary]:
    rows = await db.execute(_summaries(slug, user).order_by(Run.id.desc()).limit(LATEST))
    return [RunSummary.model_validate(row, from_attributes=True) for row in rows]


@router.get("/{run_id}")
async def read_trace(run_id: int, db: Db, slug: Slug, user: CurrentUser) -> Trace:
    row = (await db.execute(_summaries(slug, user).where(Run.id == run_id))).one_or_none()
    if row is None:
        raise HTTPException(404, "no such run")
    run = await db.get_one(Run, run_id, populate_existing=True)
    steps = await db.scalars(select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.seq))
    return Trace(
        run=RunSummary.model_validate(row, from_attributes=True),
        answer=run.answer,
        error=run.error,
        steps=[_step(step) for step in steps],
    )


def _step(step: RunStep) -> TraceStep:
    message: dict[str, Any] = step.message or {}
    return TraceStep(
        seq=step.seq,
        kind=step.kind,
        model=step.model,
        tool_name=step.tool_name,
        prompt_tokens=step.prompt_tokens,
        completion_tokens=step.completion_tokens,
        latency_ms=step.latency_ms,
        error=step.error,
        text=message.get("content"),
        calls=[
            ToolCallOut(name=c["function"]["name"], arguments=c["function"]["arguments"])
            for c in message.get("tool_calls", [])
        ],
        created_at=step.created_at,
    )
