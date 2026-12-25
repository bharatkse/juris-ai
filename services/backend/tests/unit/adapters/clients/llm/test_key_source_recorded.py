"""
Every LLM client call records which key it used (llm_call_token_usage
key_source): Groq, xAI and Anthropic the key's source (global | env), the
local provider "none"; on generate and stream, on success and failure,
including a call that found no key or a key that wouldn't decrypt, and
through the wrappers (RoleBoundLLMClient, FailoverLLMClient), which
delegate to these. A recorded key_source of None therefore only comes
from a caller that isn't an LLM client; core.quota counts None as a
deployment key.
"""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Callable, Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

import adapters.clients.llm as llm_package
from adapters.clients.llm import anthropic as anthropic_module
from adapters.clients.llm import xai as xai_module
from adapters.clients.llm.anthropic import AnthropicClient
from adapters.clients.llm.base import LLMClient
from adapters.clients.llm.groq import GroqClient
from adapters.clients.llm.local import LocalLLMClient
from adapters.clients.llm.xai import XAIClient
from core.enums import LLMProviderEnum
from core.exceptions.client import ClientError
from core.exceptions.credentials import CredentialDecryptError
from core.request_context import bind_request_context
from core.token_usage import LLMCallTokenUsageDTO, install_token_usage_sink
from tests.builders.adapters.clients.llm import build_llm_request
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore

XAI_URL = "https://api.x.ai/v1"
ANTHROPIC_URL = "https://api.anthropic.com"
_ANTHROPIC_OK = {
    "id": "msg_1",
    "type": "message",
    "role": "assistant",
    "model": "m",
    "content": [{"type": "text", "text": "ok"}],
    "stop_reason": "end_turn",
    "usage": {"input_tokens": 3, "output_tokens": 1},
}
_ANTHROPIC_SSE = (
    'event: message_start\ndata: {"type":"message_start","message":{"id":"msg_1",'
    '"usage":{"input_tokens":3,"output_tokens":0}}}\n\n'
    'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,'
    '"delta":{"type":"text_delta","text":"ok"}}\n\n'
    'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"},'
    '"usage":{"output_tokens":1}}\n\n'
    'event: message_stop\ndata: {"type":"message_stop"}\n\n'
)
_OK = {
    "id": "c",
    "object": "chat.completion",
    "created": 0,
    "model": "m",
    "choices": [
        {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}
    ],
    "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
}
_SSE = (
    'data: {"id":"c","object":"chat.completion.chunk","created":0,"model":"m",'
    '"choices":[{"index":0,"delta":{"content":"ok"},"finish_reason":null}]}\n\n'
    'data: {"id":"c","object":"chat.completion.chunk","created":0,"model":"m",'
    '"choices":[{"index":0,"delta":{},"finish_reason":"stop"}],'
    '"usage":{"prompt_tokens":3,"completion_tokens":1,"total_tokens":4}}\n\n'
    "data: [DONE]\n\n"
)


@pytest.fixture
def events() -> Iterator[list[LLMCallTokenUsageDTO]]:
    recorded: list[LLMCallTokenUsageDTO] = []
    install_token_usage_sink(recorded.append)
    try:
        with bind_request_context() as context:
            context.user_id = "user_a"
            yield recorded
    finally:
        install_token_usage_sink(None)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(xai_module.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(anthropic_module.asyncio, "sleep", AsyncMock())


def _answer(status: int) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if status != 200:
            return httpx.Response(status, json={"error": {"message": "no"}})
        if b'"stream":true' in request.content.replace(b" ", b""):
            return httpx.Response(200, text=_SSE, headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=_OK)

    return httpx.MockTransport(handler)


def _anthropic_answer(status: int) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if status != 200:
            return httpx.Response(status, json={"type": "error", "error": {"type": "api_error"}})
        if b'"stream":true' in request.content.replace(b" ", b""):
            return httpx.Response(
                200, text=_ANTHROPIC_SSE, headers={"content-type": "text/event-stream"}
            )
        return httpx.Response(200, json=_ANTHROPIC_OK)

    return httpx.MockTransport(handler)


def _store(source: str) -> StaticCredentialStore:
    keys = {
        LLMProviderEnum.GROQ: "gsk-k",
        LLMProviderEnum.XAI: "xai-k",
        LLMProviderEnum.ANTHROPIC: "sk-ant-k",
    }
    if source == "global":
        return StaticCredentialStore(keys)
    return StaticCredentialStore()  # no key anywhere


def _groq(source: str, status: int) -> LLMClient:
    client = GroqClient(credentials=_store(source), model="m")
    client._client._client._transport = _answer(status)
    return client


def _xai(source: str, status: int) -> LLMClient:
    client = XAIClient(credentials=_store(source), model="m", base_url=XAI_URL)
    client._http = httpx.AsyncClient(base_url=XAI_URL, transport=_answer(status))
    return client


def _anthropic(source: str, status: int) -> LLMClient:
    client = AnthropicClient(credentials=_store(source), model="m", base_url=ANTHROPIC_URL)
    client._http = httpx.AsyncClient(base_url=ANTHROPIC_URL, transport=_anthropic_answer(status))
    return client


def _local(_source: str, status: int) -> LLMClient:
    client = LocalLLMClient(base_url="http://ollama:11434", model="qwen3:8b")
    message = SimpleNamespace(content="ok")
    done = SimpleNamespace(
        message=message, done=True, done_reason="stop", prompt_eval_count=3, eval_count=1
    )

    async def chat(**kwargs: object) -> object:
        if status != 200:
            raise httpx.ConnectError("down")
        if kwargs.get("stream"):

            async def chunks() -> AsyncIterator[object]:
                yield done

            return chunks()
        return done

    client._client.chat = chat  # type: ignore[method-assign]
    return client


Build = Callable[[str, int], LLMClient]
HOSTED: list[tuple[str, Build]] = [("groq", _groq), ("xai", _xai), ("anthropic", _anthropic)]


async def _call(client: LLMClient, mode: str) -> None:
    if mode == "generate":
        await client.generate(request=build_llm_request())
    else:
        async for _ in client.stream(request=build_llm_request()):
            pass


@pytest.mark.parametrize("mode", ["generate", "stream"])
@pytest.mark.parametrize(("name", "build"), HOSTED, ids=[n for n, _ in HOSTED])
async def test_a_hosted_call_records_its_keys_source(events, name, build, mode) -> None:
    await _call(build("global", 200), mode)

    (event,) = events
    assert (event.provider, event.status, event.key_source) == (name, "ok", "global")


@pytest.mark.parametrize("mode", ["generate", "stream"])
@pytest.mark.parametrize(("name", "build"), HOSTED, ids=[n for n, _ in HOSTED])
async def test_a_refused_hosted_call_records_its_keys_source(events, name, build, mode) -> None:
    with pytest.raises(ClientError):
        await _call(build("global", 500), mode)

    assert {(e.status, e.key_source) for e in events} == {("error", "global")}


@pytest.mark.parametrize("mode", ["generate", "stream"])
@pytest.mark.parametrize(("name", "build"), HOSTED, ids=[n for n, _ in HOSTED])
async def test_a_call_with_no_key_records_none(events, name, build, mode) -> None:
    with pytest.raises(ClientError):
        await _call(build("missing", 200), mode)

    (event,) = events
    assert (event.status, event.key_source) == ("error", "none")


@pytest.mark.parametrize(("name", "build"), HOSTED, ids=[n for n, _ in HOSTED])
async def test_a_key_that_wont_open_records_global(events, name, build) -> None:
    client = build("global", 200)
    client._credentials.get_api_key = AsyncMock(  # type: ignore[attr-defined]
        side_effect=CredentialDecryptError(provider=name)
    )

    with pytest.raises(CredentialDecryptError):
        await client.generate(request=build_llm_request(metadata={"llm_role": "query"}))

    (event,) = events
    assert event.key_source == "global"


@pytest.mark.parametrize("mode", ["generate", "stream"])
@pytest.mark.parametrize("status", [200, 503])
async def test_a_local_call_records_none(events, mode, status) -> None:
    if status == 200:
        await _call(_local("", status), mode)
    else:
        with pytest.raises(ClientError):
            await _call(_local("", status), mode)

    (event,) = events
    assert (event.provider, event.key_source) == ("local", "none")


def test_every_concrete_client_is_covered() -> None:
    """A new LLMClient in adapters/clients/llm must be added above."""

    import pkgutil
    from importlib import import_module

    concrete = set()
    for info in pkgutil.iter_modules(llm_package.__path__, "adapters.clients.llm."):
        module = import_module(info.name)
        for obj in vars(module).values():
            if (
                inspect.isclass(obj)
                and issubclass(obj, LLMClient)
                and obj.__module__ == module.__name__
                and not inspect.isabstract(obj)
            ):
                concrete.add(obj.__name__)

    # FailoverLLMClient and InternalLLMClient delegate every call to two of these.
    assert concrete == {
        "GroqClient",
        "XAIClient",
        "AnthropicClient",
        "LocalLLMClient",
        "FailoverLLMClient",
        "InternalLLMClient",
    }
