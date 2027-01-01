"""The Run Inspector's data, and the run id on every log line."""

import asyncio
import io
import json
import logging
from collections.abc import Callable

import pytest
import structlog
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.llm import ModelReply, ScriptedModel, ToolCall
from app.agent.service import execute_run
from app.logs import configure_logging
from app.main import app
from app.models import RunStep
from app.routers.sim import get_company_slug
from app.world.routing import FakeRouter
from tests.factories import log_in, make_company
from tests.test_runs import Launched, ask, launched, sessions  # noqa: F401  # fixtures


@pytest.fixture
async def run_id(
    client: AsyncClient,
    launched: Launched,  # noqa: F811
    sessions: Callable,  # noqa: F811
    db_session: AsyncSession,
) -> int:
    await log_in(client, "dispatcher")
    asked = await ask(client, "How many trucks?")
    call = ToolCall("c1", "get_fleet_status", "{}")
    model = ScriptedModel(
        [
            ModelReply(tool_calls=[call], prompt_tokens=10, completion_tokens=5, latency_ms=300),
            ModelReply(content="Six.", prompt_tokens=20, completion_tokens=1, latency_ms=200),
        ]
    )
    await execute_run(sessions, asked["id"], model, FakeRouter())
    db_session.add(
        RunStep(run_id=asked["id"], seq=9, kind="retry", error="HTTP 429, waited 2 s", latency_ms=7)
    )
    await db_session.commit()
    return asked["id"]


async def test_a_trace_shows_every_step(client: AsyncClient, run_id: int) -> None:
    trace = (await client.get(f"/api/traces/{run_id}")).json()
    first, tool, last, retry = trace["steps"]
    assert first["calls"] == [{"name": "get_fleet_status", "arguments": "{}"}]
    assert (tool["kind"], tool["tool_name"]) == ("tool", "get_fleet_status")
    assert "6 trucks" in tool["text"]
    assert last["text"] == trace["answer"] == "Six."
    assert retry["error"] == "HTTP 429, waited 2 s"
    run = trace["run"]
    assert (run["model_calls"], run["tool_calls"], run["retries"], run["tokens"]) == (2, 1, 1, 36)
    assert run["latency_ms"] >= 507


async def test_managers_see_all_runs_and_dispatchers_only_their_own(
    client: AsyncClient, run_id: int
) -> None:
    assert [r["id"] for r in (await client.get("/api/traces")).json()] == [run_id]
    await log_in(client, "manager")
    [seen] = (await client.get("/api/traces")).json()
    assert (seen["id"], seen["asked_by"]) == (run_id, "demo-dispatcher")
    mine = await ask(client, "And mine?")

    await log_in(client, "dispatcher")
    assert [r["id"] for r in (await client.get("/api/traces")).json()] == [run_id]
    assert (await client.get(f"/api/traces/{mine['id']}")).status_code == 404


async def test_another_company_sees_nothing(
    client: AsyncClient, run_id: int, db_session: AsyncSession
) -> None:
    await log_in(client, "manager")
    await make_company(db_session, "other-co")
    app.dependency_overrides[get_company_slug] = lambda: "other-co"
    assert (await client.get("/api/traces")).json() == []
    assert (await client.get(f"/api/traces/{run_id}")).status_code == 404


async def test_every_log_line_of_a_run_has_its_id() -> None:
    ours = logging.getLogger("app")
    before = (ours.handlers, ours.level, ours.propagate)
    configure_logging()
    lines = io.StringIO()
    handler = ours.handlers[0]
    assert isinstance(handler, logging.StreamHandler)
    handler.setStream(lines)

    async def work(run_id: int) -> None:
        structlog.contextvars.bind_contextvars(run_id=run_id)
        await asyncio.sleep(0)  # let the other one run in between
        structlog.stdlib.get_logger("app.x").info("new style", step=1)
        logging.getLogger("app.y").warning("old style")

    try:
        await asyncio.gather(asyncio.create_task(work(1)), asyncio.create_task(work(2)))
    finally:
        ours.handlers, ours.level, ours.propagate = before
        structlog.reset_defaults()
    logged = [json.loads(line) for line in lines.getvalue().splitlines()]
    assert sorted((entry["event"], entry["run_id"]) for entry in logged) == [
        ("new style", 1),
        ("new style", 2),
        ("old style", 1),
        ("old style", 2),
    ]
