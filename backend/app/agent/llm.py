"""The only door to a language model (ADR 0008).

The harness talks to `Model`. Behind it is either a real provider or a script written by a test.
Messages use the OpenAI chat format, because every provider we use speaks it.
"""

from dataclasses import dataclass, field
from typing import Any, Protocol

from openai import AsyncOpenAI, BadRequestError

Message = dict[str, Any]
ToolSchema = dict[str, Any]

CALL_TIMEOUT_S = 60


class InvalidToolCall(Exception):
    """The model wrote a tool call that the provider refused to pass on. Asking again can work."""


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
