"""The agent loop: ask the model, run the tools it wants, repeat until it answers.

Every step is saved and committed before the next one starts (ADR 0010, 0024).
"""

from time import perf_counter  # a stopwatch for latency, not a clock (ADR 0021)

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.answer import Answer, present
from app.agent.llm import InvalidToolCall, Message, Model
from app.agent.registry import ToolContext, ToolRegistry
from app.models import Run, RunStep

MAX_STEPS = 8


class RunFailed(Exception):
    """The run cannot give an answer. The message says why."""


async def run_agent(
    run: Run,
    model: Model,
    registry: ToolRegistry,
    messages: list[Message],
    ctx: ToolContext,
    max_steps: int = MAX_STEPS,
) -> None:
    """Drive a committed, running `run` to its end. The result is on the row, never raised."""
    session, run_id = ctx.session, run.id  # after a rollback, reading run.id would need a query
    try:
        text = await _loop(run_id, model, registry, messages, ctx, max_steps)
        answer = await present(session, run_id, text)
    except Exception as exc:
        await session.rollback()  # a broken transaction refuses every query until this
        reason = str(exc) if isinstance(exc, RunFailed) else f"{type(exc).__name__}: {exc}"
        await _finish(session, run_id, status="failed", error=reason)
    else:
        await _finish(session, run_id, status="completed", answer=answer)
    await session.refresh(run)


async def _loop(
    run_id: int,
    model: Model,
    registry: ToolRegistry,
    messages: list[Message],
    ctx: ToolContext,
    max_steps: int,
) -> str:
    history = list(messages)  # a copy: the caller keeps its own list
    seq = 0

    async def save(step: RunStep, message: Message) -> None:
        """Add one message to the log and to the history, so the two can never differ."""
        nonlocal seq
        seq += 1
        step.run_id, step.seq, step.message = run_id, seq, message
        ctx.session.add(step)
        await ctx.session.commit()  # also gives the connection back before a slow model call
        history.append(message)

    for _ in range(max_steps):
        started = perf_counter()
        try:
            reply = await model.complete(history, registry.schemas())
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
                latency_ms=_ms_since(started),
            ),
            reply.as_message(),
        )

        if not reply.tool_calls:
            if not reply.content:
                raise RunFailed("The model returned an empty reply.")
            return reply.content

        for call in reply.tool_calls:
            started = perf_counter()
            result = await registry.call(call.name, call.arguments, ctx)
            await save(
                RunStep(
                    kind="tool",
                    tool_name=call.name,
                    latency_ms=_ms_since(started),
                    error=result.content if result.is_error else None,
                ),
                {"role": "tool", "tool_call_id": call.id, "content": result.content},
            )

    raise RunFailed(f"No answer after {max_steps} model calls.")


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
