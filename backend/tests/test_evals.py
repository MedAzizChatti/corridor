"""The eval runner itself: a wrong grader would lie to us about the model. No network."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from app.agent.llm import ModelReply, ScriptedModel, ToolCall
from app.db import engine
from app.models import Company, Run
from app.world.routing import FakeRouter
from evals.cases import Case, load_case, load_cases
from evals.grade import Outcome, grade
from evals.run import Try, World, frozen_world, run_try, summarize
from tests.factories import small_scenario

CASE = """
id: trucks
world_time: 2026-10-29T12:20:00Z
turns: ["How many trucks are on the road?"]
expect:
  tools: [get_fleet_status]
"""


def write(folder: Path, text: str) -> Path:
    path = folder / "case.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def case(**expect: object) -> Case:
    return Case.model_validate(
        {
            "id": "trucks",
            "world_time": "2026-10-29T12:20:00Z",
            "turns": ["How many trucks?"],
            "expect": expect or {"says": ["6"]},
        }
    )


# --- 1. Cases


def test_a_case_file_loads(tmp_path: Path) -> None:
    loaded = load_case(write(tmp_path, CASE))
    assert loaded.id == "trucks"
    assert loaded.turns == ["How many trucks are on the road?"]
    assert loaded.expect.tools == ["get_fleet_status"]


@pytest.mark.parametrize(
    ("right", "wrong"),
    [
        ("turns:", "turn:"),
        ("tools:", "tool:"),  # inside `expect`, where a typo would silently check nothing
        ("  tools: [get_fleet_status]", "  {}"),  # a case that checks nothing always passes
        ("  tools: [get_fleet_status]", '  says: ["("]'),  # a broken pattern
    ],
)
def test_a_mistake_in_a_case_is_refused(tmp_path: Path, right: str, wrong: str) -> None:
    with pytest.raises(ValidationError):
        load_case(write(tmp_path, CASE.replace(right, wrong)))


def test_the_real_cases_load_and_have_different_ids() -> None:
    cases = load_cases()
    assert len(cases) >= 8
    assert len({c.id for c in cases}) == len(cases)


@pytest.mark.parametrize(
    ("case_id", "answer", "right"),
    [
        # Real answers of Nemotron, graded wrongly by the first version of the cases.
        ("warehouses-fr", "WH-BOS (Boston), WH-HFD et WH-NWK. Les autres entrepôts (Baltimore, "
         "Philadelphia, Richmond) ne sont pas affectés.", True),
        ("warehouses-fr", "Les entrepôts sont Boston, Hartford, Newark et Richmond.", False),
        ("s1-affected-en", "The storm is affecting 18 shipments across 13 trucks.", False),
        ("s1-affected-en", "18 shipments on the road, carried by 13 trucks.", False),
        ("s1-affected-en", "18 shipments are affected, with 13 trucks already inside.", True),
    ],
)  # fmt: skip
def test_the_patterns_of_the_real_cases(case_id: str, answer: str, right: bool) -> None:
    [found] = [c for c in load_cases() if c.id == case_id]
    only_text = found.expect.model_copy(
        update={"tools": [], "artifact": None, "views": [], "language": None}
    )
    assert (grade(only_text, Outcome(answer=answer)) == []) is right


# --- 2. Graders: each one with a run that passes and a run that fails


GOOD = Outcome(
    answer="Two deliveries are affected: S001 and S004.",
    tools=["get_hazards", "find_affected_shipments"],
    artifacts={"shipments": {"S001", "S004"}},
    views=["map", "table"],
)


@pytest.mark.parametrize(
    ("expect", "bad", "reason"),
    [
        ({"tools": ["find_affected_shipments"]}, Outcome(tools=["get_hazards"]), "not called"),
        (
            {"artifact": {"type": "shipments", "codes": ["S001", "S004"]}},
            Outcome(artifacts={"shipments": {"S001", "S009"}}),
            "missing S004, extra S009",
        ),
        ({"artifact": {"type": "shipments", "codes": ["S001", "S004"]}}, Outcome(), "no shipments"),
        ({"views": ["map", "table"]}, Outcome(views=["table"]), "no map"),
        ({"says": ["S001", "S004"]}, Outcome(answer="Only S001."), "does not say 'S004'"),
        ({"never_says": ["S010"]}, Outcome(answer="S001 and S010."), "says 'S010'"),
        ({"language": "en"}, Outcome(answer="Les camions sont dans la zone."), "not in en"),
    ],
)
def test_graders(expect: dict, bad: Outcome, reason: str) -> None:
    checks = case(**expect).expect
    assert grade(checks, GOOD) == []
    [why] = grade(checks, bad)
    assert reason in why


def test_french_is_recognised() -> None:
    checks = case(language="fr").expect
    assert grade(checks, Outcome(answer="Trois entrepôts sont dans la zone dangereuse.")) == []
    assert grade(checks, Outcome(answer="Three warehouses are in the danger zone."))


# --- 3. Several tries


def tries(*results: str) -> list[Try]:
    return [Try(result=r, reasons=[], answer=None) for r in results]  # pyright: ignore[reportArgumentType]


@pytest.mark.parametrize(
    ("results", "pass_all", "rate"),
    [
        (["pass", "pass", "pass"], True, 1.0),
        (["pass", "pass", "fail"], False, 2 / 3),
        (["pass", "pass", "error"], None, 1.0),  # we do not know yet
        (["fail", "error", "error"], False, 0.0),  # one wrong answer already decides it
        (["error", "error", "error"], None, None),
    ],
)
def test_all_tries_must_pass(results: list[str], pass_all: bool | None, rate: float | None) -> None:
    summary = summarize("trucks", tries(*results))
    assert (summary["pass_all"], summary["pass_rate"]) == (pass_all, rate)


# --- 4. One try, from the question to the grade, in a real database

FLEET = ModelReply(
    tool_calls=[ToolCall("c1", "get_fleet_status", "{}")], prompt_tokens=100, completion_tokens=10
)


@pytest.fixture
async def world() -> AsyncIterator[World]:
    until = datetime(2026, 10, 29, 12, 20, tzinfo=UTC)
    async with frozen_world(engine, small_scenario(), FakeRouter(), until) as conn:
        yield conn
    await engine.dispose()  # every test has its own event loop


async def test_a_right_and_a_wrong_answer(world: World) -> None:
    right = await run_try(
        world, ScriptedModel([FLEET, ModelReply(content="There are 6.")]), case(), FakeRouter()
    )
    assert (right.result, right.tokens, right.models) == ("pass", 110, ["scripted"])
    wrong = await run_try(
        world, ScriptedModel([FLEET, ModelReply(content="There are 5.")]), case(), FakeRouter()
    )
    assert wrong.result == "fail" and "'6'" in wrong.reasons[0]


async def test_a_provider_failure_is_an_error_not_a_wrong_answer(world: World) -> None:
    result = await run_try(
        world, ScriptedModel([FLEET, TimeoutError("too slow")]), case(), FakeRouter()
    )
    assert result.result == "error"
    assert result.reasons == ["TimeoutError: too slow"]


async def test_our_account_id_never_reaches_the_public_results(world: World) -> None:
    error = RuntimeError("Limit reached in `org_01abc`, {'user_id': 'user_2xyz'}")
    result = await run_try(world, ScriptedModel([error]), case(), FakeRouter())
    assert "01abc" not in str(result) and "2xyz" not in str(result)


async def test_an_agent_that_never_answers_is_wrong(world: World) -> None:
    result = await run_try(world, ScriptedModel([FLEET] * 8), case(), FakeRouter())
    assert result.result == "fail" and "No answer" in result.reasons[0]


async def test_every_turn_is_asked_and_only_the_last_is_graded(world: World) -> None:
    two = case(says=["six"]).model_copy(update={"turns": ["How many trucks?", "In words?"]})
    model = ScriptedModel([ModelReply(content="6"), ModelReply(content="six")])
    result = await run_try(world, model, two, FakeRouter())
    assert result.result == "pass"
    assert [m["content"] for m in model.calls[1][1:]] == ["How many trucks?", "6", "In words?"]


async def test_every_try_sees_the_same_world(world: World) -> None:
    runs = select(func.count()).select_from(Run)
    before = await world.conn.scalar(runs)
    seen = []
    for _ in range(2):
        model = ScriptedModel([FLEET, ModelReply(content="6")])
        await run_try(world, model, case(), FakeRouter())
        header, tool_result = model.calls[1][0]["content"], model.calls[1][-1]["content"]
        assert "2026-10-29T12:20:00+00:00" in header
        assert "in_transit" in tool_result  # the world really moved before the question
        seen.append(tool_result.split("(trucks)")[1])  # without the artifact id
    assert seen[0] == seen[1]
    assert await world.conn.scalar(runs) == before


async def test_the_world_disappears_afterwards() -> None:
    until = datetime(2026, 10, 29, 12, 1, tzinfo=UTC)
    async with frozen_world(engine, small_scenario(), FakeRouter(), until) as world:
        found = select(func.count()).select_from(Company).where(Company.id == world.company_id)
        assert await world.conn.scalar(found) == 1
    async with engine.connect() as conn:
        assert await conn.scalar(found) == 0
    await engine.dispose()


def test_a_summary_can_be_saved_as_json() -> None:
    saved = json.loads(json.dumps(summarize("trucks", tries("pass", "fail"))))
    assert [t["result"] for t in saved["tries"]] == ["pass", "fail"]
