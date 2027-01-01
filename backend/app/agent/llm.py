"""The only door to a language model (ADR 0008).

The harness talks to `Model`. Behind it is either a real provider or a script written by a test.
Messages use the OpenAI chat format, because every provider we use speaks it.
"""

import asyncio
import contextlib
import random
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from time import perf_counter  # a stopwatch for latency, not a clock (ADR 0021)
from typing import Any, Protocol

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    BadRequestError,
)

from app.settings import Settings

Message = dict[str, Any]
ToolSchema = dict[str, Any]

CALL_TIMEOUT_S = 60
MAX_ATTEMPTS = 4  # per model
MAX_WAIT_S = 20  # a provider that asks for more is no help now: use the next model


class InvalidToolCall(Exception):
    """The model wrote a tool call that the provider refused to pass on. Asking again can work."""


class ProviderFailed(Exception):
    """The provider said "OK" but sent no answer."""


class ModelUnavailable(Exception):
    """Every model in the list failed. The message is for the user."""


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # raw text written by the model: it may not even be valid JSON


@dataclass(frozen=True)
class ModelReply:
    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    model: str = "scripted"
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0  # of this call alone, without earlier attempts and waiting

    def as_message(self) -> Message:
        """This reply as a history message, ready to send back on the next call."""
        message: Message = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            message["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": call.arguments},
                }
                for call in self.tool_calls
            ]
        return message


@dataclass(frozen=True)
class FailedAttempt:
    model: str
    reason: str
    latency_ms: int
    wait_s: float | None  # the pause before the next attempt; None = this model is given up


Report = Callable[[FailedAttempt], Awaitable[None]]


async def ignore(_: FailedAttempt) -> None:
    pass


class Model(Protocol):
    name: str

    async def complete(
        self, messages: list[Message], tools: list[ToolSchema], report: Report = ignore
    ) -> ModelReply:
        """`report` is told about every failed attempt while the call is still going on."""
        ...


class OpenAIModel:
    """Any OpenAI-compatible provider: OpenRouter, Groq, Gemini, Ollama."""

    def __init__(self, client: AsyncOpenAI, model: str) -> None:
        self._client = client
        self.name = model

    async def complete(
        self, messages: list[Message], tools: list[ToolSchema], report: Report = ignore
    ) -> ModelReply:
        started = perf_counter()
        request: dict[str, Any] = {"model": self.name, "messages": messages}
        if tools:  # some providers reject an empty list
            request["tools"] = tools
        try:
            response = await self._client.chat.completions.create(**request)
        except BadRequestError as exc:
            # Groq checks tool names itself, so our registry never sees this mistake.
            if exc.code == "tool_use_failed":
                raise InvalidToolCall(str(exc)) from exc
            raise
        if not response.choices:  # OpenRouter can hide an error inside a 200
            raise ProviderFailed(f"{self.name} sent no answer: {response.model_extra}")
        message = response.choices[0].message
        return ModelReply(
            content=message.content,
            tool_calls=[
                ToolCall(call.id, call.function.name, call.function.arguments)
                for call in message.tool_calls or []
                if call.type == "function"
            ],
            model=response.model,
            prompt_tokens=response.usage.prompt_tokens if response.usage else 0,
            completion_tokens=response.usage.completion_tokens if response.usage else 0,
            latency_ms=round((perf_counter() - started) * 1000),
        )


class ReliableModel:
    """Try a model up to four times, then the next one in the list (ADR 0023).

    Only temporary failures are tried again. Each call starts with the first model, so one run
    can use both; the step log records which one answered.
    """

    def __init__(
        self, models: Sequence[Model], sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    ) -> None:
        self._models = models
        self._sleep = sleep
        self.name = models[0].name

    async def complete(
        self, messages: list[Message], tools: list[ToolSchema], report: Report = ignore
    ) -> ModelReply:
        for model in self._models:
            for attempt in range(1, MAX_ATTEMPTS + 1):
                started = perf_counter()
                try:
                    return await model.complete(messages, tools)
                except (APIConnectionError, APIStatusError, ProviderFailed) as exc:
                    if isinstance(exc, APIStatusError) and not _is_temporary(exc.status_code):
                        raise
                    wait_s = _wait_s(exc, attempt)
                    latency_ms = round((perf_counter() - started) * 1000)
                    await report(FailedAttempt(model.name, _reason(exc), latency_ms, wait_s))
                if wait_s is None:
                    break  # the next model
                await self._sleep(wait_s)
        raise ModelUnavailable("The language model is busy or down. Please ask again later.")


def _is_temporary(status: int) -> bool:
    # 402: no credit left. Waiting does not help, but another provider does.
    return status in (402, 408, 429) or status >= 500


def _wait_s(exc: Exception, attempt: int) -> float | None:
    """Seconds before the next attempt. None = stop asking this model."""
    if attempt == MAX_ATTEMPTS:
        return None
    asked_s = 0.0
    if isinstance(exc, APIStatusError):
        if exc.status_code == 402:
            return None
        with contextlib.suppress(ValueError):  # it may also be a date: then we use our own wait
            asked_s = float(exc.response.headers.get("retry-after", 0))
    if asked_s > MAX_WAIT_S:
        return None
    # The random part keeps many clients from coming back at the same moment.
    return max(asked_s, 2 ** (attempt - 1)) + random.random()


def _reason(exc: Exception) -> str:
    """Short, and never the provider's own text: it can contain our account id."""
    if isinstance(exc, APIStatusError):
        return f"HTTP {exc.status_code}"
    if isinstance(exc, APITimeoutError):
        return "no answer in time"
    return "connection failed" if isinstance(exc, APIConnectionError) else "empty answer"


@asynccontextmanager
async def open_model(settings: Settings) -> AsyncIterator[Model]:
    """The model described in the settings, with its backup if there is one."""
    # Ollama needs no key, but the SDK refuses an empty one.
    async with AsyncExitStack() as stack:
        main = await stack.enter_async_context(
            make_client(settings.llm_base_url, settings.llm_api_key or "none")
        )
        models: list[Model] = [OpenAIModel(main, settings.llm_model)]
        if settings.llm_fallback_model:
            backup = await stack.enter_async_context(
                make_client(settings.llm_fallback_base_url, settings.llm_fallback_api_key or "none")
            )
            models.append(OpenAIModel(backup, settings.llm_fallback_model))
        yield ReliableModel(models)


def make_client(base_url: str, api_key: str) -> AsyncOpenAI:
    # max_retries=0: retries are our own code (ADR 0023), so that every attempt is recorded.
    return AsyncOpenAI(base_url=base_url, api_key=api_key, timeout=CALL_TIMEOUT_S, max_retries=0)


class ScriptedModel:
    """A fake model that plays back prepared replies. No network, no cost, always the same.

    Put an exception in the script to simulate a provider failure.
    `calls` keeps what the harness sent each time, so a test can check it.
    """

    def __init__(self, script: list[ModelReply | Exception]) -> None:
        self.name = "scripted"
        self._script = list(script)
        self.calls: list[list[Message]] = []

    async def complete(
        self, messages: list[Message], tools: list[ToolSchema], report: Report = ignore
    ) -> ModelReply:
        self.calls.append(list(messages))  # a copy: the harness keeps appending to its own list
        if not self._script:
            raise AssertionError(f"ScriptedModel: unexpected call number {len(self.calls)}")
        reply = self._script.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply
