"""The agent loop: ask the model, run the tools it wants, repeat until it answers.

Every step is saved and committed before the next one starts (ADR 0010, 0024).
"""

import asyncio
from dataclasses import replace
from time import perf_counter  # a stopwatch for latency, not a clock (ADR 0021)

import structlog
from openai import APIStatusError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.answer import Answer, present
from app.agent.llm import FailedAttempt, InvalidToolCall, Message, Model, ModelUnavailable
from app.agent.registry import ToolContext, ToolRegistry, ToolResult
from app.models import Run, RunStep

log = structlog.stdlib.get_logger(__name__)

MAX_STEPS = 8
DEADLINE_S = 180  # real seconds of work; the time a person needs to decide does not count


class RunFailed(Exception):
    """The run cannot give an answer. The message says why."""


async def run_agent(
    run: Run,
    model: Model,
    registry: ToolRegistry,
    start: list[Message],
    ctx: ToolContext,
    max_steps: int = MAX_STEPS,
    deadline_s: float = DEADLINE_S,
) -> None:
    """Drive a committed, running `run` until it ends or waits for a person.

    `start` is the system prompt, the earlier turns and the question. Everything after that
    comes from the saved steps, so a new run, a resumed run and a crashed run are the same case.
    The result is on the row, never raised.
    """
    session, run_id = ctx.session, run.id  # after a rollback, reading run.id would need a query
    try:
        text = await _loop(run_id, model, registry, start, ctx, max_steps, deadline_s)
        answer = None if text is None else await present(session, run_id, text)
    except Exception as exc:
        await session.rollback()  # a broken transaction refuses every query until this
        log.error("run_failed", reason=type(exc).__name__, exc_info=exc)
        await _finish(session, run_id, status="failed", error=_reason(exc))
    else:
        # Waiting is not an end: this commit also saves the proposal, so the two never differ.
        status = "awaiting_approval" if answer is None else "completed"
        await _finish(session, run_id, status=status, answer=answer)
        log.info("run_stopped", status=status)
    await session.refresh(run)


def _reason(exc: Exception) -> str:
    if isinstance(exc, (RunFailed, ModelUnavailable)):
        return str(exc)
    if isinstance(exc, APIStatusError):  # its text can contain our account id: only in the log
        return f"The language model refused the request (HTTP {exc.status_code})."
    return f"{type(exc).__name__}: {exc}"


async def _loop(
    run_id: int,
    model: Model,
    registry: ToolRegistry,
    start: list[Message],
    ctx: ToolContext,
    max_steps: int,
    deadline_s: float,
) -> str | None:
    """The final text, or None when a proposal waits for a decision."""
    deadline = asyncio.get_running_loop().time() + deadline_s
    done = (
        await ctx.session.scalars(
            select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.seq)
        )
    ).all()
    history = start + [step.message for step in done if step.message is not None]
    saved = [(step.seq, step.kind) for step in done]
    asked = sum(step.kind in ("model", "error") for step in done)

    async def save(step: RunStep, message: Message | None = None) -> None:
        """Add one step to the log and its message to the history, so the two never differ."""
        step.run_id, step.message = run_id, message
        step.seq = saved[-1][0] + 1 if saved else 1
        saved.append((step.seq, step.kind))
        ctx.session.add(step)
        await ctx.session.commit()  # also gives the connection back before a slow model call
        if message is not None:
            history.append(message)
        log.info(
            "step",
            seq=step.seq,
            kind=step.kind,
            model=step.model,
            tool=step.tool_name,
            latency_ms=step.latency_ms,
            failed=step.error is not None,
        )

    async def save_retry(failed: FailedAttempt) -> None:
        """Saved at once, so the page can say why it takes longer. The model never sees it."""
        pause = "gave up" if failed.wait_s is None else f"waited {failed.wait_s:.0f} s"
        await save(
            RunStep(
                kind="retry",
                model=failed.model,
                latency_ms=failed.latency_ms,
                error=f"{failed.reason}, {pause}",
            )
        )

    while True:
        # First the calls without a result: just asked for, or lost in a crash.
        proposed = False
        # The model reply these calls belong to. It makes their ids unique inside the run.
        reply_seq = max((s for s, kind in saved if kind == "model"), default=0)
        for call_id, name, arguments in _unanswered(history):
            started = perf_counter()
            if proposed:
                result = ToolResult("Not done: a proposal is waiting for a decision.", True)
            else:
                call_ctx = replace(ctx, tool_call_id=f"{reply_seq}:{call_id}")
                result = await registry.call(name, arguments, call_ctx)
            if result.proposed is not None:
                proposed = True  # its result is the decision, written when it is made
                continue
            await save(
                RunStep(
                    kind="tool",
                    tool_name=name,
                    latency_ms=_ms_since(started),
                    error=result.content if result.is_error else None,
                ),
                {"role": "tool", "tool_call_id": call_id, "content": result.content},
            )
        if proposed:
            return None

        if asked >= max_steps:
            raise RunFailed(f"No answer after {max_steps} model calls.")
        asked += 1
        started = perf_counter()
        limit = asyncio.timeout_at(deadline)
        try:
            async with limit:
                reply = await model.complete(history, registry.schemas(), save_retry)
        except TimeoutError as exc:
            if limit.expired():
                raise RunFailed(f"No answer after {deadline_s:.0f} seconds.") from exc
            raise
        except InvalidToolCall as exc:
            # The reply is lost, but the model must know why, or it repeats the same mistake.
            step = RunStep(kind="error", latency_ms=_ms_since(started), error=str(exc))
            await save(step, _refused(exc, registry))
            continue
        await save(
            RunStep(
                kind="model",
                model=reply.model,
                prompt_tokens=reply.prompt_tokens,
                completion_tokens=reply.completion_tokens,
                latency_ms=reply.latency_ms,
            ),
            reply.as_message(),
        )
        if not reply.tool_calls:
            if not reply.content:
                raise RunFailed("The model returned an empty reply.")
            return reply.content


def _unanswered(history: list[Message]) -> list[tuple[str, str, str]]:
    """The calls of the last reply that have no result yet: (id, name, arguments).

    Only the last reply: some providers use the same ids again in every reply.
    """
    last = max((i for i, m in enumerate(history) if m["role"] == "assistant"), default=None)
    if last is None:
        return []
    answered = {m["tool_call_id"] for m in history[last:] if m["role"] == "tool"}
    return [
        (call["id"], call["function"]["name"], call["function"]["arguments"])
        for call in history[last].get("tool_calls", [])
        if call["id"] not in answered
    ]


async def _finish(
    session: AsyncSession,
    run_id: int,
    status: str,
    answer: Answer | None = None,
    error: str | None = None,
) -> None:
    await session.execute(
        update(Run)
        .where(Run.id == run_id, Run.status == "running")  # never overwrite a cancelled run
        .values(
            status=status,
            answer=answer and answer.message,
            views=answer and answer.views,
            error=error,
        )
        .execution_options(synchronize_session=False)
    )
    await session.commit()


def _refused(exc: InvalidToolCall, registry: ToolRegistry) -> Message:
    names = ", ".join(schema["function"]["name"] for schema in registry.schemas())
    return {
        "role": "system",
        "content": f"Your last tool call was refused: {exc}\nThe only tools are: {names}. "
        "If you are ready to answer, write the final message as plain text, not as a tool call.",
    }


def _ms_since(started: float) -> int:
    return round((perf_counter() - started) * 1000)
