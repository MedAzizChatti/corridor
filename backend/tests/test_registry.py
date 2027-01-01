"""The registry without a model and without a database: one small fake tool is enough."""

import json
from datetime import UTC, datetime
from typing import cast

import pytest
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.registry import Tool, ToolArgs, ToolContext, ToolError, ToolRegistry, ToolResult
from app.world.routing import FakeRouter
from tests.factories import DISPATCHER

CTX = ToolContext(
    session=cast(AsyncSession, None),  # the fake tool never touches the database
    company_id=1,
    run_id=1,
    sim_time=datetime(2026, 10, 29, 14, tzinfo=UTC),
    router=FakeRouter(),
    actor=DISPATCHER,
)


class TruckArgs(ToolArgs):
    code: str = Field(description="Truck code, for example T01")
    limit: int = 5


async def find_truck(ctx: ToolContext, args: TruckArgs) -> str:
    if args.code == "T99":
        raise ToolError("No truck T99. Trucks: T01, T02.")
    if args.code == "BUG":
        raise KeyError("our own mistake")
    return f"{args.code} limit={args.limit} company={ctx.company_id}"


FIND_TRUCK = Tool("find_truck", "Find one truck by its code.", TruckArgs, find_truck, "dispatcher")


@pytest.fixture
def registry() -> ToolRegistry:
    return ToolRegistry([FIND_TRUCK])


def test_schemas_describe_the_tool_to_the_model(registry: ToolRegistry) -> None:
    [schema] = registry.schemas()

    assert schema["type"] == "function"
    assert schema["function"]["name"] == "find_truck"
    assert schema["function"]["description"] == "Find one truck by its code."
    parameters = schema["function"]["parameters"]
    assert parameters["properties"]["code"]["description"] == "Truck code, for example T01"
    assert parameters["required"] == ["code"]
    json.dumps(schema)  # it must survive the trip to the provider


async def test_valid_call_gives_the_tool_a_validated_object(registry: ToolRegistry) -> None:
    # args.code and args.limit only work on an object, and limit=5 comes from the Pydantic default.
    result = await registry.call("find_truck", '{"code": "T01"}', CTX)

    assert result == ToolResult("T01 limit=5 company=1")
    assert not result.is_error


async def test_unknown_tool_lists_the_tools_that_exist(registry: ToolRegistry) -> None:
    result = await registry.call("find_boat", "{}", CTX)

    assert result.is_error
    assert "find_boat" in result.content
    assert "find_truck" in result.content


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ('{"code": "T0', "Invalid JSON"),
        ("", "Invalid JSON"),
        ('{"code": "T01", "limit": "many"}', "limit"),
        ("{}", "code"),
        ('{"code": "T01", "colour": "red"}', "colour"),
    ],
    ids=["broken JSON", "empty text", "wrong type", "missing", "unknown argument"],
)
async def test_bad_arguments_return_an_error_that_names_the_problem(
    registry: ToolRegistry, arguments: str, expected: str
) -> None:
    result = await registry.call("find_truck", arguments, CTX)

    assert result.is_error
    assert expected in result.content


async def test_every_problem_is_reported_at_once(registry: ToolRegistry) -> None:
    result = await registry.call("find_truck", '{"limit": "many"}', CTX)

    assert "code" in result.content
    assert "limit" in result.content


async def test_tool_error_becomes_a_message_for_the_model(registry: ToolRegistry) -> None:
    result = await registry.call("find_truck", '{"code": "T99"}', CTX)

    assert result == ToolResult("No truck T99. Trucks: T01, T02.", is_error=True)


async def test_our_own_bug_is_not_swallowed(registry: ToolRegistry) -> None:
    with pytest.raises(KeyError):
        await registry.call("find_truck", '{"code": "BUG"}', CTX)


def test_same_name_twice_is_refused() -> None:
    with pytest.raises(ValueError, match="find_truck"):
        ToolRegistry([FIND_TRUCK, FIND_TRUCK])
