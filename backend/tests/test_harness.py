"""The loop with a scripted model and a real database. No network."""

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime

import httpx2 as httpx
import pytest
from openai import AuthenticationError
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.harness import run_agent
from app.agent.llm import (
    FailedAttempt,
    InvalidToolCall,
    Message,
    ModelReply,
    ModelUnavailable,
    Report,
    ScriptedModel,
    ToolCall,
    ToolSchema,
    ignore,
)
from app.agent.registry import Tool, ToolArgs, ToolContext, ToolRegistry
from app.models import Run, RunStep, Thread
from app.world.routing import FakeRouter
from tests.factories import DISPATCHER, make_company

START: list[Message] = [
    {"role": "system", "content": "You are a test."},
    {"role": "user", "content": "How many trucks?"},
]


class CountArgs(ToolArgs):
    status: str


async def count_trucks(ctx: ToolContext, args: CountArgs) -> str:
    return f"3 trucks are {args.status}"


class NoArgs(ToolArgs):
    pass


async def broken_sql(ctx: ToolContext, args: NoArgs) -> str:
    await ctx.session.execute(text("SELECT * FROM no_such_table"))
    return "never reached"


async def cancel_run(ctx: ToolContext, args: NoArgs) -> str:
    """Stands in for a user who cancels while the agent is working."""
    await ctx.session.execute(
        update(Run).values(status="cancelled").execution_options(synchronize_session=False)
    )
    return "done"


REGISTRY = ToolRegistry(
    [
        Tool("count_trucks", "Count trucks by status.", CountArgs, count_trucks, "dispatcher"),
        Tool("broken_sql", "Has a bug.", NoArgs, broken_sql, "dispatcher"),
        Tool("cancel_run", "Cancels the run.", NoArgs, cancel_run, "dispatcher"),
    ]
)


def ask(*calls: ToolCall, content: str | None = None) -> ModelReply:
    return ModelReply(content=content, tool_calls=list(calls), prompt_tokens=10)


def count(id: str, status: str = "idle") -> ToolCall:
    return ToolCall(id, "count_trucks", f'{{"status": "{status}"}}')


@pytest.fixture
async def run(db_session: AsyncSession) -> Run:
    thread = Thread(company_id=(await make_company(db_session)).id)
    db_session.add(thread)
    await db_session.flush()
    run = Run(
        thread_id=thread.id,
        user_message="How many trucks?",
        sim_time=datetime(2026, 10, 29, 14, tzinfo=UTC),
    )
    db_session.add(run)
    await db_session.commit()
    return run


@pytest.fixture
async def ctx(db_session: AsyncSession, run: Run) -> ToolContext:
    thread = await db_session.get_one(Thread, run.thread_id)
    return ToolContext(
        db_session, thread.company_id, run.id, run.sim_time, FakeRouter(), DISPATCHER
    )


async def steps_of(session: AsyncSession, run: Run) -> Sequence[RunStep]:
    query = select(RunStep).where(RunStep.run_id == run.id).order_by(RunStep.seq)
    return (await session.scalars(query.execution_options(populate_existing=True))).all()


async def test_text_reply_completes_the_run(ctx: ToolContext, run: Run) -> None:
    model = ScriptedModel([ModelReply(content="Three.", prompt_tokens=10, completion_tokens=2)])
    await run_agent(run, model, REGISTRY, START, ctx)

    assert (run.status, run.answer, run.error) == ("completed", "Three.", None)
    [step] = await steps_of(ctx.session, run)
    assert (step.seq, step.kind, step.model) == (1, "model", "scripted")
    assert (step.prompt_tokens, step.completion_tokens) == (10, 2)
    assert step.latency_ms is not None


async def test_two_tools_then_an_answer(ctx: ToolContext, run: Run) -> None:
    model = ScriptedModel(
        [ask(count("a")), ask(count("b", "in_transit")), ModelReply(content="Three each.")]
    )
    await run_agent(run, model, REGISTRY, START, ctx)

    assert (run.status, run.answer) == ("completed", "Three each.")
    steps = await steps_of(ctx.session, run)
    assert [(s.seq, s.kind) for s in steps] == [
        (1, "model"),
        (2, "tool"),
        (3, "model"),
        (4, "tool"),
        (5, "model"),
    ]
    assert steps[1].tool_name == "count_trucks"


async def test_two_calls_in_one_reply_each_get_their_result(ctx: ToolContext, run: Run) -> None:
    model = ScriptedModel([ask(count("a"), count("b", "loading")), ModelReply(content="ok")])
    await run_agent(run, model, REGISTRY, START, ctx)

    assert model.calls[1][-2:] == [
        {"role": "tool", "tool_call_id": "a", "content": "3 trucks are idle"},
        {"role": "tool", "tool_call_id": "b", "content": "3 trucks are loading"},
    ]


async def test_text_next_to_a_tool_call_is_not_the_answer(ctx: ToolContext, run: Run) -> None:
    model = ScriptedModel([ask(count("a"), content="Let me check."), ModelReply(content="Three.")])
    await run_agent(run, model, REGISTRY, START, ctx)

    assert run.answer == "Three."


async def test_model_can_correct_bad_arguments(ctx: ToolContext, run: Run) -> None:
    bad = ToolCall("a", "count_trucks", '{"state": "idle"}')
    model = ScriptedModel([ask(bad), ask(count("b")), ModelReply(content="Three.")])
    await run_agent(run, model, REGISTRY, START, ctx)

    assert run.status == "completed"
    assert "status" in model.calls[1][-1]["content"]  # the model was told what is missing
    steps = await steps_of(ctx.session, run)
    assert steps[1].error is not None  # and the trace shows the failed attempt
    assert steps[3].error is None


async def test_endless_tool_calls_stop_at_max_steps(ctx: ToolContext, run: Run) -> None:
    model = ScriptedModel([ask(count(str(i))) for i in range(10)])
    await run_agent(run, model, REGISTRY, START, ctx, max_steps=3)

    assert len(model.calls) == 3
    assert run.status == "failed"
    assert run.error is not None and "3" in run.error


async def test_model_failure_keeps_the_steps_before_it(ctx: ToolContext, run: Run) -> None:
    model = ScriptedModel([ask(count("a")), TimeoutError("provider is slow")])
    await run_agent(run, model, REGISTRY, START, ctx)

    assert (run.status, run.error) == ("failed", "TimeoutError: provider is slow")
    assert [s.kind for s in await steps_of(ctx.session, run)] == ["model", "tool"]


async def test_a_call_refused_by_the_provider_is_tried_again(ctx: ToolContext, run: Run) -> None:
    model = ScriptedModel(
        [ask(count("a")), InvalidToolCall("no tool 'JSON'"), ModelReply(content="Three.")]
    )
    await run_agent(run, model, REGISTRY, START, ctx)

    assert (run.status, run.answer) == ("completed", "Three.")
    # Asking again without a word made the real model repeat the same mistake 6 times.
    *same, feedback = model.calls[2]
    assert same == model.calls[1]
    assert "no tool 'JSON'" in feedback["content"] and "count_trucks" in feedback["content"]
    steps = await steps_of(ctx.session, run)
    assert [(s.seq, s.kind) for s in steps] == [
        (1, "model"),
        (2, "tool"),
        (3, "error"),
        (4, "model"),
    ]
    assert (steps[2].message, steps[2].error) == (feedback, "no tool 'JSON'")


async def test_refused_calls_count_towards_max_steps(ctx: ToolContext, run: Run) -> None:
    model = ScriptedModel([InvalidToolCall("again") for _ in range(5)])
    await run_agent(run, model, REGISTRY, START, ctx, max_steps=2)

    assert (run.status, len(model.calls)) == ("failed", 2)


async def test_database_error_in_a_tool_still_marks_the_run_failed(
    ctx: ToolContext, run: Run
) -> None:
    model = ScriptedModel([ask(ToolCall("a", "broken_sql", "{}"))])
    await run_agent(run, model, REGISTRY, START, ctx)

    assert run.status == "failed"
    assert run.error is not None and "no_such_table" in run.error
    assert [s.kind for s in await steps_of(ctx.session, run)] == ["model"]


async def test_empty_reply_is_a_failure_not_an_empty_answer(ctx: ToolContext, run: Run) -> None:
    await run_agent(run, ScriptedModel([ModelReply(content="")]), REGISTRY, START, ctx)

    assert run.status == "failed"
    assert run.error is not None and "empty" in run.error


async def test_finishing_never_overwrites_a_cancelled_run(ctx: ToolContext, run: Run) -> None:
    model = ScriptedModel([ask(ToolCall("a", "cancel_run", "{}")), ModelReply(content="Three.")])
    await run_agent(run, model, REGISTRY, START, ctx)

    assert (run.status, run.answer) == ("cancelled", None)


async def test_saved_steps_rebuild_the_conversation(ctx: ToolContext, run: Run) -> None:
    model = ScriptedModel([ask(count("a"), count("b")), ask(count("c")), ModelReply(content="ok")])
    start = list(START)
    await run_agent(run, model, REGISTRY, start, ctx)

    saved = [step.message for step in await steps_of(ctx.session, run)]
    assert START + saved[:-1] == model.calls[-1]  # the last saved step is the answer itself
    assert start == START  # the caller's list was not changed


class BusyModel(ScriptedModel):
    """Its provider is busy once before every answer."""

    async def complete(
        self, messages: list[Message], tools: list[ToolSchema], report: Report = ignore
    ) -> ModelReply:
        await report(FailedAttempt("busy-model", "HTTP 429", 120, 2.4))
        return await super().complete(messages, tools)


async def test_a_retry_is_in_the_trace_but_not_in_the_conversation(
    ctx: ToolContext, run: Run
) -> None:
    model = BusyModel([ask(count("a")), ModelReply(content="Three.")])
    await run_agent(run, model, REGISTRY, START, ctx, max_steps=2)  # retries are not steps

    assert run.status == "completed"
    steps = await steps_of(ctx.session, run)
    assert [s.kind for s in steps] == ["retry", "model", "tool", "retry", "model"]
    assert (steps[0].model, steps[0].error) == ("busy-model", "HTTP 429, waited 2 s")
    assert [m["role"] for m in model.calls[1]] == ["system", "user", "assistant", "tool"]


class SlowModel(ScriptedModel):
    async def complete(
        self, messages: list[Message], tools: list[ToolSchema], report: Report = ignore
    ) -> ModelReply:
        await asyncio.sleep(60)
        raise AssertionError("never reached")


async def test_a_run_has_a_deadline(ctx: ToolContext, run: Run) -> None:
    await run_agent(run, SlowModel([]), REGISTRY, START, ctx, deadline_s=0.05)
    assert run.status == "failed"
    assert run.error is not None and run.error.startswith("No answer after")


async def test_the_user_never_sees_the_providers_own_error_text(ctx: ToolContext, run: Run) -> None:
    response = httpx.Response(401, request=httpx.Request("POST", "https://llm.test"))
    refused = AuthenticationError("bad key sk-123 of org_abc", response=response, body=None)
    await run_agent(run, ScriptedModel([refused]), REGISTRY, START, ctx)
    assert run.error == "The language model refused the request (HTTP 401)."


async def test_when_every_model_is_down_the_message_is_for_people(
    ctx: ToolContext, run: Run
) -> None:
    await run_agent(run, ScriptedModel([ModelUnavailable("Ask later.")]), REGISTRY, START, ctx)
    assert (run.status, run.error) == ("failed", "Ask later.")
