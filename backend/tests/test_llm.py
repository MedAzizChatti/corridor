import json

import httpx2 as httpx  # the HTTP library inside the OpenAI SDK
import pytest
from openai import APIStatusError, AsyncOpenAI, BadRequestError

from app.agent.llm import (
    FallbackModel,
    InvalidToolCall,
    Message,
    ModelReply,
    OpenAIModel,
    ScriptedModel,
    ToolCall,
)

USER: Message = {"role": "user", "content": "hi"}
TOOL = {"type": "function", "function": {"name": "get_hazards", "parameters": {}}}


def provider(message: dict, seen: list[dict]) -> OpenAIModel:
    """A real OpenAI client whose network is replaced by a prepared answer."""

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "id": "x",
                "object": "chat.completion",
                "created": 0,
                "model": "real-model-name",
                "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
            },
        )

    client = AsyncOpenAI(
        base_url="https://llm.test/v1",
        api_key="test",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    return OpenAIModel(client, "asked-model-name")


async def test_text_reply_with_model_and_tokens() -> None:
    seen: list[dict] = []
    reply = await provider({"role": "assistant", "content": "hello"}, seen).complete([USER], [])

    assert (reply.content, reply.tool_calls) == ("hello", [])
    assert (reply.model, reply.prompt_tokens, reply.completion_tokens) == ("real-model-name", 11, 7)
    assert "tools" not in seen[0]


async def test_tool_calls_round_trip_through_the_history() -> None:
    wire = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "c1",
                "type": "function",
                "function": {"name": "get_hazards", "arguments": "{broken"},
            }
        ],
    }
    seen: list[dict] = []
    reply = await provider(wire, seen).complete([USER], [TOOL])

    assert reply.tool_calls == [ToolCall("c1", "get_hazards", "{broken")]  # passed on untouched
    assert reply.as_message() == wire
    assert seen[0]["tools"] == [TOOL]


@pytest.mark.parametrize(
    ("code", "expected"),
    [("tool_use_failed", InvalidToolCall), ("model_not_found", BadRequestError)],
)
async def test_a_refused_tool_call_is_the_models_mistake_other_400s_are_ours(
    code: str, expected: type[Exception]
) -> None:
    # The real answer of Groq when gpt-oss-120b called a tool named JSON (30 December 2026).
    error = {"message": "attempted to call tool 'JSON'", "code": code}
    transport = httpx.MockTransport(lambda _: httpx.Response(400, json={"error": error}))
    client = AsyncOpenAI(
        base_url="https://llm.test/v1",
        api_key="test",
        http_client=httpx.AsyncClient(transport=transport),
    )
    with pytest.raises(expected, match="'JSON'"):
        await OpenAIModel(client, "m").complete([USER], [TOOL])


def failing(status: int) -> OpenAIModel:
    transport = httpx.MockTransport(lambda _: httpx.Response(status, json={"error": {}}))
    client = AsyncOpenAI(
        base_url="https://llm.test/v1",
        api_key="test",
        http_client=httpx.AsyncClient(transport=transport),
        max_retries=0,
    )
    return OpenAIModel(client, "main")


@pytest.mark.parametrize("status", [402, 429, 503])
async def test_the_backup_answers_when_the_main_provider_cannot(status: int) -> None:
    backup = ScriptedModel([ModelReply(content="hi", model="backup")])
    reply = await FallbackModel(failing(status), backup).complete([USER], [TOOL])
    assert (reply.content, reply.model) == ("hi", "backup")
    assert backup.calls == [[USER]]


@pytest.mark.parametrize("status", [400, 401])
async def test_our_own_mistakes_are_not_hidden_by_the_backup(status: int) -> None:
    backup = ScriptedModel([ModelReply(content="hi")])
    with pytest.raises(APIStatusError):
        await FallbackModel(failing(status), backup).complete([USER], [TOOL])
    assert backup.calls == []


async def test_a_reply_without_choices_goes_to_the_backup() -> None:
    # OpenRouter can answer 200 with only an error inside.
    transport = httpx.MockTransport(
        lambda _: httpx.Response(200, json={"error": {"code": 502, "message": "upstream"}})
    )
    client = AsyncOpenAI(
        base_url="https://llm.test/v1",
        api_key="test",
        http_client=httpx.AsyncClient(transport=transport),
    )
    backup = ScriptedModel([ModelReply(content="hi")])
    reply = await FallbackModel(OpenAIModel(client, "main"), backup).complete([USER], [])
    assert reply.content == "hi"


async def test_scripted_model_plays_replies_then_fails_loudly() -> None:
    model = ScriptedModel([ModelReply(content="one"), TimeoutError("slow")])
    history = [USER]

    assert (await model.complete(history, [])).content == "one"
    history.append(USER)
    with pytest.raises(TimeoutError):
        await model.complete(history, [])
    with pytest.raises(AssertionError, match="call number 3"):
        await model.complete(history, [])
    assert [len(call) for call in model.calls] == [1, 2, 2]
