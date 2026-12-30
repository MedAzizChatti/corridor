"""The only door to a language model (ADR 0008).

The harness talks to `Model`. Behind it is either a real provider or a script written by a test.
Messages use the OpenAI chat format, because every provider we use speaks it.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Protocol

from openai import APIConnectionError, APIStatusError, AsyncOpenAI, BadRequestError

from app.settings import Settings

log = logging.getLogger(__name__)

Message = dict[str, Any]
ToolSchema = dict[str, Any]

CALL_TIMEOUT_S = 60


class InvalidToolCall(Exception):
    """The model wrote a tool call that the provider refused to pass on. Asking again can work."""


class ProviderFailed(Exception):
    """The provider said "OK" but sent no answer."""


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


class Model(Protocol):
    async def complete(self, messages: list[Message], tools: list[ToolSchema]) -> ModelReply: ...


class OpenAIModel:
    """Any OpenAI-compatible provider: OpenRouter, Groq, Gemini, Ollama."""

    def __init__(self, client: AsyncOpenAI, model: str) -> None:
        self._client = client
        self._model = model

    async def complete(self, messages: list[Message], tools: list[ToolSchema]) -> ModelReply:
        request: dict[str, Any] = {"model": self._model, "messages": messages}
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
            raise ProviderFailed(f"{self._model} sent no answer: {response.model_extra}")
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
        )


class FallbackModel:
    """Ask the main model; if its provider is busy or down, ask the backup (ADR 0023).

    Each call decides again, so one run can use both. The step log records which one answered.
    """

    def __init__(self, main: Model, backup: Model) -> None:
        self._main = main
        self._backup = backup

    async def complete(self, messages: list[Message], tools: list[ToolSchema]) -> ModelReply:
        try:
            return await self._main.complete(messages, tools)
        except (APIConnectionError, APIStatusError, ProviderFailed) as exc:
            if isinstance(exc, APIStatusError) and not _is_temporary(exc.status_code):
                raise
            log.warning("main model failed (%s), using the backup", type(exc).__name__)
            return await self._backup.complete(messages, tools)


def _is_temporary(status: int) -> bool:
    # 402: no credit left. Waiting does not help, but another provider does.
    return status in (402, 408, 429) or status >= 500


@asynccontextmanager
async def open_model(settings: Settings) -> AsyncIterator[Model]:
    """The model described in the settings, with its backup if there is one."""
    # Ollama needs no key, but the SDK refuses an empty one.
    async with AsyncExitStack() as stack:
        main = await stack.enter_async_context(
            make_client(settings.llm_base_url, settings.llm_api_key or "none")
        )
        model: Model = OpenAIModel(main, settings.llm_model)
        if settings.llm_fallback_model:
            backup = await stack.enter_async_context(
                make_client(settings.llm_fallback_base_url, settings.llm_fallback_api_key or "none")
            )
            model = FallbackModel(model, OpenAIModel(backup, settings.llm_fallback_model))
        yield model


def make_client(base_url: str, api_key: str) -> AsyncOpenAI:
    # max_retries=0: retries are our own code (ADR 0023), so that every attempt is recorded.
    return AsyncOpenAI(base_url=base_url, api_key=api_key, timeout=CALL_TIMEOUT_S, max_retries=0)


class ScriptedModel:
    """A fake model that plays back prepared replies. No network, no cost, always the same.

    Put an exception in the script to simulate a provider failure.
    `calls` keeps what the harness sent each time, so a test can check it.
    """

    def __init__(self, script: list[ModelReply | Exception]) -> None:
        self._script = list(script)
        self.calls: list[list[Message]] = []

    async def complete(self, messages: list[Message], tools: list[ToolSchema]) -> ModelReply:
        self.calls.append(list(messages))  # a copy: the harness keeps appending to its own list
        if not self._script:
            raise AssertionError(f"ScriptedModel: unexpected call number {len(self.calls)}")
        reply = self._script.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply
