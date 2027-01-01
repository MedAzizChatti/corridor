import json
from collections.abc import Callable

import httpx2 as httpx  # the HTTP library inside the OpenAI SDK
import pytest
from openai import APIStatusError, AsyncOpenAI, BadRequestError

from app.agent.llm import (
    FailedAttempt,
    InvalidToolCall,
    Message,
    ModelReply,
    ModelUnavailable,
    OpenAIModel,
    ReliableModel,
    ScriptedModel,
    ToolCall,
    make_client,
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


def failing(status: int, headers: dict[str, str] | None = None) -> OpenAIModel:
    return answering(lambda _: httpx.Response(status, headers=headers, json={"error": {}}))


def answering(handler: Callable[[httpx.Request], httpx.Response]) -> OpenAIModel:
    client = make_client("https://llm.test/v1", "test").with_options(
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    return OpenAIModel(client, "main")


class Watch:
    """Remembers the pauses and the reports. Nothing really waits."""

    def __init__(self) -> None:
        self.pauses: list[float] = []
        self.failed: list[FailedAttempt] = []

    async def sleep(self, seconds: float) -> None:
        self.pauses.append(seconds)

    async def report(self, failed: FailedAttempt) -> None:
        self.failed.append(failed)


@pytest.fixture
def watch() -> Watch:
    return Watch()


async def test_a_busy_provider_is_asked_again_after_growing_pauses(watch: Watch) -> None:
    replies = iter([429, 503, 500])

    def handler(_: httpx.Request) -> httpx.Response:
        status = next(replies, None)
        if status is not None:
            return httpx.Response(status, json={"error": {"message": "user_secret123"}})
        message = {"role": "assistant", "content": "hi"}
        choice = {"index": 0, "finish_reason": "stop", "message": message}
        body = {"id": "x", "object": "chat.completion", "created": 0, "model": "m"}
        return httpx.Response(200, json={**body, "choices": [choice]})

    backup = ScriptedModel([])
    model = ReliableModel([answering(handler), backup], watch.sleep)
    reply = await model.complete([USER], [], watch.report)

    assert reply.content == "hi"
    assert backup.calls == []
    assert [int(pause) for pause in watch.pauses] == [1, 2, 4]  # plus a random part below 1
    # Never the provider's own text: it can contain our account id.
    assert [f.reason for f in watch.failed] == ["HTTP 429", "HTTP 503", "HTTP 500"]
    assert [f.wait_s for f in watch.failed] == watch.pauses


async def test_retry_after_is_respected(watch: Watch) -> None:
    backup = ScriptedModel([ModelReply(content="hi")])
    model = ReliableModel([failing(429, {"retry-after": "9"}), backup], watch.sleep)
    await model.complete([USER], [], watch.report)
    assert [int(pause) for pause in watch.pauses] == [9, 9, 9]


@pytest.mark.parametrize(("status", "headers"), [(402, {}), (429, {"retry-after": "3600"})])
async def test_the_backup_answers_at_once_when_waiting_is_useless(
    status: int, headers: dict[str, str], watch: Watch
) -> None:
    backup = ScriptedModel([ModelReply(content="hi", model="backup")])
    model = ReliableModel([failing(status, headers), backup], watch.sleep)
    reply = await model.complete([USER], [TOOL], watch.report)
    assert (reply.content, reply.model) == ("hi", "backup")
    assert (watch.pauses, len(watch.failed)) == ([], 1)


async def test_the_backup_answers_after_four_attempts(watch: Watch) -> None:
    # OpenRouter can answer 200 with only an error inside.
    empty = answering(lambda _: httpx.Response(200, json={"error": {"code": 502}}))
    backup = ScriptedModel([ModelReply(content="hi")])
    reply = await ReliableModel([empty, backup], watch.sleep).complete([USER], [], watch.report)
    assert reply.content == "hi"
    assert [f.reason for f in watch.failed] == ["empty answer"] * 4
    assert watch.failed[-1].wait_s is None


async def test_a_timeout_is_temporary_and_everything_down_is_said_clearly(watch: Watch) -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(ModelUnavailable, match="ask again later"):
        await ReliableModel([answering(slow)], watch.sleep).complete([USER], [], watch.report)
    assert [f.reason for f in watch.failed] == ["no answer in time"] * 4


@pytest.mark.parametrize("status", [400, 401])
async def test_our_own_mistakes_are_not_tried_again(status: int, watch: Watch) -> None:
    backup = ScriptedModel([ModelReply(content="hi")])
    with pytest.raises(APIStatusError):
        await ReliableModel([failing(status), backup], watch.sleep).complete([USER], [TOOL])
    assert (backup.calls, watch.pauses) == ([], [])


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
