"""
GroqClient reads its API key from the CredentialStore on every call and
sets it on the request through an httpx hook: the client holds no key,
the SDK only ever sees a placeholder, and the SDK's debug logging
(GROQ_LOG=debug logs request options, headers included) never sees it.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime

import httpx
import pytest
from pydantic import SecretStr

from adapters.clients.llm.groq import PLACEHOLDER_API_KEY, GroqClient
from core.credentials import KeySourceEnum, ResolvedApiKey
from core.enums import LLMProviderEnum
from core.exceptions.client import ClientAuthenticationError
from core.exceptions.credentials import LLMCredentialMissingError
from core.llm_models import ListedModel
from tests.builders.adapters.clients.llm import build_llm_request
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore

KEY_1 = "gsk_first-key-1111"
KEY_2 = "gsk_second-key-2222"

_COMPLETION = {
    "id": "r",
    "object": "chat.completion",
    "created": 0,
    "model": "m",
    "choices": [
        {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}
    ],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}


class _Recorder:
    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.auth_headers: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.auth_headers.append(request.headers.get("Authorization", ""))
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "nope"}})
        return httpx.Response(200, json=_COMPLETION)


def _client(store: StaticCredentialStore, recorder: _Recorder) -> GroqClient:
    client = GroqClient(credentials=store, model="m")
    # The SDK's own httpx client keeps its event hooks; only the transport
    # is swapped so no request leaves the process.
    client._client._client._transport = httpx.MockTransport(recorder)
    return client


async def test_each_request_carries_the_stores_current_key() -> None:
    store, recorder = StaticCredentialStore({LLMProviderEnum.GROQ: KEY_1}), _Recorder()
    client = _client(store, recorder)

    await client.generate(request=build_llm_request())
    store.keys[LLMProviderEnum.GROQ] = KEY_2
    await client.generate(request=build_llm_request())

    assert recorder.auth_headers == [f"Bearer {KEY_1}", f"Bearer {KEY_2}"]
    assert store.reads == 2


async def test_the_client_holds_no_key() -> None:
    store = StaticCredentialStore({LLMProviderEnum.GROQ: KEY_1})
    client = _client(store, _Recorder())

    await client.generate(request=build_llm_request())

    assert KEY_1 not in repr(vars(client))
    assert client._client.api_key == PLACEHOLDER_API_KEY
    assert not hasattr(client, "_api_key_value")


async def test_a_missing_key_raises_before_any_request() -> None:
    recorder = _Recorder()
    client = _client(StaticCredentialStore(), recorder)

    with pytest.raises(LLMCredentialMissingError):
        await client.generate(request=build_llm_request())

    assert recorder.auth_headers == []


async def test_sdk_debug_logging_never_sees_the_key(caplog: pytest.LogCaptureFixture) -> None:
    store = StaticCredentialStore({LLMProviderEnum.GROQ: KEY_1})
    client = _client(store, _Recorder())

    # What GROQ_LOG=debug turns on (groq._utils._logs: the "groq" logger).
    with caplog.at_level(logging.DEBUG):
        logging.getLogger("groq").setLevel(logging.DEBUG)
        try:
            await client.generate(request=build_llm_request())
        finally:
            logging.getLogger("groq").setLevel(logging.NOTSET)

    sdk_lines = [r for r in caplog.records if r.name.startswith("groq")]
    assert any("Request options" in r.getMessage() for r in sdk_lines), "debug logging was off"
    for record in caplog.records:
        assert KEY_1 not in record.getMessage()
        assert KEY_1 not in json.dumps(record.__dict__, default=str)


async def test_the_placeholder_is_what_the_sdk_would_send_without_the_hook() -> None:
    recorder = _Recorder()
    client = _client(StaticCredentialStore({LLMProviderEnum.GROQ: KEY_1}), recorder)
    client._client._client.event_hooks = {"request": [], "response": []}

    await client.generate(request=build_llm_request())

    assert recorder.auth_headers == [f"Bearer {PLACEHOLDER_API_KEY}"]


async def test_concurrent_calls_each_send_their_own_key() -> None:
    """
    Two calls in flight at once on one client, with different keys: the key
    travels in a ContextVar set for that call only, so neither sees the
    other's. The server holds both requests until both have arrived.
    """

    import asyncio
    from contextvars import ContextVar

    caller: ContextVar[str] = ContextVar("caller")

    class _PerCallerStore(StaticCredentialStore):
        async def get_api_key(self, provider: LLMProviderEnum) -> ResolvedApiKey:
            self.reads += 1
            key = KEY_1 if caller.get() == "one" else KEY_2
            return ResolvedApiKey(key=SecretStr(key), source=KeySourceEnum.GLOBAL)

    both_arrived = asyncio.Event()
    seen: dict[str, str] = {}

    async def server(request: httpx.Request) -> httpx.Response:
        prompt = json.loads(request.content)["messages"][-1]["content"]
        seen[prompt] = request.headers["Authorization"]
        if len(seen) == 2:
            both_arrived.set()
        await asyncio.wait_for(both_arrived.wait(), timeout=5)
        return httpx.Response(200, json=_COMPLETION)

    client = GroqClient(credentials=_PerCallerStore(), model="m")
    client._client._client._transport = httpx.MockTransport(server)

    from tests.builders.adapters.clients.llm import build_llm_message

    async def call(name: str) -> None:
        caller.set(name)
        await client.generate(
            request=build_llm_request(messages=(build_llm_message(content=name),))
        )

    await asyncio.gather(call("one"), call("two"))

    assert seen == {"one": f"Bearer {KEY_1}", "two": f"Bearer {KEY_2}"}


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.com/openai/v1/chat/completions",
        "https://api.groq.com.evil.example/openai/v1/chat/completions",
        "https://api.groq.com/other/path",
    ],
)
async def test_the_hook_sets_the_key_only_on_requests_to_groq_s_base_url(url: str) -> None:
    from pydantic import SecretStr

    from adapters.clients.llm import groq as groq_module

    hook = groq_module._authorizer(httpx.URL("https://api.groq.com/openai/v1/"))
    token = groq_module._request_api_key.set(SecretStr(KEY_1))
    try:
        foreign = httpx.Request("POST", url)
        await hook(foreign)
        groq = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
        await hook(groq)
    finally:
        groq_module._request_api_key.reset(token)

    assert "Authorization" not in foreign.headers
    assert groq.headers["Authorization"] == f"Bearer {KEY_1}"


async def test_the_key_is_gone_from_the_context_after_the_call() -> None:
    from adapters.clients.llm import groq as groq_module

    client = _client(StaticCredentialStore({LLMProviderEnum.GROQ: KEY_1}), _Recorder())

    await client.generate(request=build_llm_request())

    assert groq_module._request_api_key.get() is None


# -- model list (key test, model check) ------------------------------------------------------------


async def test_listing_gets_the_models_and_their_dates_with_the_stores_key() -> None:
    seen: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "object": "list",
                "data": [
                    {
                        "id": "openai/gpt-oss-120b",
                        "object": "model",
                        "created": 1_754_000_000,
                        "owned_by": "x",
                    },
                    {"id": "qwen/qwen3-32b", "object": "model", "created": 0, "owned_by": "x"},
                ],
            },
        )

    store = StaticCredentialStore({LLMProviderEnum.GROQ: KEY_1})
    client = GroqClient(credentials=store, model="m")
    client._client._client._transport = httpx.MockTransport(server)

    assert await client.list_models() == [
        ListedModel(
            model="openai/gpt-oss-120b", created_at=datetime.fromtimestamp(1_754_000_000, tz=UTC)
        ),
        # No usable date: none (sorted last by "latest").
        ListedModel(model="qwen/qwen3-32b"),
    ]

    (request,) = seen
    assert (request.method, request.url.path) == ("GET", "/openai/v1/models")
    assert request.headers["Authorization"] == f"Bearer {KEY_1}"


async def test_a_rejected_listing_is_an_authentication_error_without_the_body(caplog) -> None:
    caplog.set_level(logging.DEBUG)
    store = StaticCredentialStore({LLMProviderEnum.GROQ: KEY_1})
    client = GroqClient(credentials=store, model="m")
    client._client._client._transport = httpx.MockTransport(
        lambda request: httpx.Response(401, json={"error": {"message": f"bad key {KEY_1}"}})
    )

    with pytest.raises(ClientAuthenticationError) as exc:
        await client.list_models()

    assert exc.value.__cause__ is None
    assert KEY_1 not in caplog.text
    assert KEY_1 not in str(exc.value)
