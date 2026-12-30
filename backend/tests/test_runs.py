"""One question over HTTP, from POST to the event stream. The model is a script."""

import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.llm import Message, ModelReply, ScriptedModel, ToolCall
from app.agent.service import execute_run
from app.db import get_db
from app.main import app
from app.models import Run
from app.routers.runs import get_launcher, get_sessions, run_events
from app.routers.sim import get_company_slug
from app.world.builder import build_world
from app.world.routing import FakeRouter
from tests.factories import make_company, small_scenario

Launched = list[tuple[int, list[Message]]]


@pytest.fixture
def sessions(db_session: AsyncSession) -> Callable:
    @asynccontextmanager
    async def same_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    return same_session


@pytest.fixture
async def launched(client: AsyncClient, db_session: AsyncSession, sessions: Callable) -> Launched:
    """The app on a small world. Runs are recorded here instead of started."""
    await build_world(db_session, small_scenario(), FakeRouter())
    await db_session.commit()
    calls: Launched = []
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_company_slug] = lambda: "test-world"
    app.dependency_overrides[get_sessions] = lambda: sessions
    app.dependency_overrides[get_launcher] = lambda: (
        lambda run_id, messages: calls.append((run_id, messages))
    )
    return calls


FLEET = ModelReply(tool_calls=[ToolCall("c1", "get_fleet_status", "{}")])


async def ask(client: AsyncClient, message: str, thread_id: int | None = None) -> dict:
    response = await client.post("/api/runs", json={"message": message, "thread_id": thread_id})
    assert response.status_code == 202, response.text
    return response.json()


async def test_question_to_answer_with_views(
    client: AsyncClient, launched: Launched, sessions: Callable
) -> None:
    created = await ask(client, "  Where are the trucks?  ")
    run_id, messages = launched[0]
    assert run_id == created["id"]
    assert messages[-1]["content"] == "Where are the trucks?"

    await execute_run(sessions, run_id, messages, ScriptedModel([FLEET, ModelReply(content="6.")]))

    body = (await client.get(f"/api/runs/{run_id}")).json()
    assert (body["status"], body["answer"]) == ("completed", "6.")
    [saved] = body["artifacts"]
    assert saved["type"] == "trucks" and len(saved["data"]["rows"]) == 6
    assert body["views"] == [
        {"type": "map", "artifacts": [saved["id"]]},
        {"type": "table", "artifacts": [saved["id"]]},
    ]


async def test_the_next_question_remembers_the_last_answer(
    client: AsyncClient, launched: Launched, sessions: Callable
) -> None:
    first = await ask(client, "Where are the trucks?")
    await execute_run(sessions, *launched[0], ScriptedModel([FLEET, ModelReply(content="Six.")]))
    [saved] = (await client.get(f"/api/runs/{first['id']}")).json()["artifacts"]

    await ask(client, "Show them again", first["thread_id"])
    _, _, assistant, user = launched[1][1]
    assert assistant["content"].startswith("Six.")
    assert saved["id"] in assistant["content"]
    assert user["content"] == "Show them again"

    # An earlier result may be shown again; its data must then travel with this run.
    view = {"type": "table", "artifacts": [saved["id"]]}
    reply = ModelReply(content=json.dumps({"message": "Here.", "views": [view]}))
    await execute_run(sessions, *launched[1], ScriptedModel([reply]))
    body = (await client.get(f"/api/runs/{launched[1][0]}")).json()
    assert body["views"] == [{"type": "map", "artifacts": [saved["id"]]}, view]
    assert [a["id"] for a in body["artifacts"]] == [saved["id"]]


async def test_stream_replays_only_what_the_browser_missed(
    client: AsyncClient, launched: Launched, sessions: Callable
) -> None:
    await ask(client, "Where are the trucks?")
    run_id, messages = launched[0]
    await execute_run(sessions, run_id, messages, ScriptedModel([FLEET, ModelReply(content="6.")]))

    events = [event async for event in run_events(sessions, run_id, after=0)]
    assert [e.split("event: ")[1].split("\n")[0] for e in events] == ["step"] * 3 + ["done"]
    assert '"tool_name": "get_fleet_status"' in events[1]
    assert '"answer":"6."' in events[-1].replace('": "', '":"')

    second_id = int(events[1].split("\n")[0].removeprefix("id: "))
    response = await client.get(
        f"/api/runs/{run_id}/stream", headers={"Last-Event-ID": str(second_id)}
    )
    assert response.text.count("event: step") == 1
    assert response.text.count("event: done") == 1


async def test_another_company_cannot_read_or_continue_a_thread(
    client: AsyncClient, launched: Launched, db_session: AsyncSession
) -> None:
    created = await ask(client, "hello")
    await make_company(db_session, "other-co")
    app.dependency_overrides[get_company_slug] = lambda: "other-co"

    assert (await client.get(f"/api/runs/{created['id']}")).status_code == 404
    assert (await client.get(f"/api/runs/{created['id']}/stream")).status_code == 404
    response = await client.post(
        "/api/runs", json={"message": "hi", "thread_id": created["thread_id"]}
    )
    assert response.status_code == 404


@pytest.mark.parametrize("message", ["", "   ", "x" * 2001])
async def test_empty_or_huge_messages_are_refused(
    client: AsyncClient, launched: Launched, message: str
) -> None:
    assert (await client.post("/api/runs", json={"message": message})).status_code == 422
    assert launched == []


async def test_without_a_model_the_api_says_so_and_saves_nothing(
    client: AsyncClient, launched: Launched, db_session: AsyncSession, monkeypatch
) -> None:
    del app.dependency_overrides[get_launcher]
    monkeypatch.setattr("app.routers.runs.get_settings", lambda: NoModel)
    before = len((await db_session.scalars(select(Run))).all())

    response = await client.post("/api/runs", json={"message": "hi"})

    assert response.status_code == 503 and "LLM_MODEL" in response.text
    assert len((await db_session.scalars(select(Run))).all()) == before


class NoModel:
    llm_model = ""
