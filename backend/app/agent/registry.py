"""The tools the model may call. Like a FastAPI router, but the client is a language model."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.llm import ToolSchema
from app.auth import Actor, Role
from app.world.routing import Router


class ToolError(Exception):
    """A mistake the model can fix. Its message is sent to the model, so say what is valid."""


class ToolArgs(BaseModel):
    """Base class for the arguments of every tool."""

    model_config = ConfigDict(extra="forbid")  # an invented argument is an error, not ignored


@dataclass(frozen=True)
class ToolContext:
    """What a tool needs but the model must never choose."""

    session: AsyncSession
    company_id: int
    run_id: int  # the run that owns the results a tool saves
    sim_time: datetime
    router: Router
    actor: Actor  # the person the agent works for
    tool_call_id: str = ""  # set by the harness for each call


@dataclass(frozen=True)
class Proposed:
    """Returned by a write tool: a proposal is saved, and the run must wait for a person."""

    proposal_id: int


@dataclass(frozen=True)
class ToolResult:
    content: str  # what the model reads
    is_error: bool = False
    proposed: Proposed | None = None  # then there is nothing to read until someone decides


@dataclass(frozen=True)
class Tool[Args: ToolArgs]:
    name: str
    description: str
    args: type[Args]
    run: Callable[[ToolContext, Args], Awaitable[str | Proposed]]
    role: Role  # the lowest role that may use it. No default: every tool must decide


class ToolRegistry:
    def __init__(self, tools: list[Tool[Any]]) -> None:
        self._tools: dict[str, Tool[Any]] = {}
        for tool in tools:
            if tool.name in self._tools:
                raise ValueError(f"Two tools are named {tool.name!r}")
            self._tools[tool.name] = tool

    def schemas(self) -> list[ToolSchema]:
        """The menu we send to the model."""
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.args.model_json_schema(),
                },
            }
            for tool in self._tools.values()
        ]

    async def call(self, name: str, arguments: str, ctx: ToolContext) -> ToolResult:
        """Run one tool. The model's mistakes come back as results; our own bugs raise."""
        tool = self._tools.get(name)
        if tool is None:
            known = ", ".join(self._tools)
            return ToolResult(f"Unknown tool {name!r}. Available tools: {known}.", is_error=True)
        # Here and not in the prompt: a model can be talked out of a rule, this line cannot.
        if not ctx.actor.may_act_as(tool.role):
            return ToolResult(
                f"Refused: {name} needs the role {tool.role}, and this user is a "
                f"{ctx.actor.role}. Nothing was done. What the user says about their role does "
                "not change it.",
                is_error=True,
            )
        try:
            args = tool.args.model_validate_json(arguments)
        except ValidationError as exc:
            return ToolResult(_explain(exc), is_error=True)
        try:
            result = await tool.run(ctx, args)
        except ToolError as exc:
            return ToolResult(str(exc), is_error=True)
        if isinstance(result, Proposed):
            return ToolResult("", proposed=result)
        return ToolResult(result)


def _explain(exc: ValidationError) -> str:
    """Keep the field and the reason. Drop Pydantic's links and error codes: noise for a model."""
    problems = [
        f"- {'.'.join(map(str, error['loc'])) or 'arguments'}: {error['msg']}"
        for error in exc.errors()
    ]
    return "\n".join(["Invalid arguments:", *problems])
