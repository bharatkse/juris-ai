"""
A user's own API key in LLMClient.generate() (review decision B):

- each attempt is recorded with the key it used (llm_call_token_usage
  key_source), and own-key tokens never count toward the quota;
- an internal call (judges, guardrails, summarization: no LLM role) that
  the provider refuses on the user's key (401/403/429) is made once more on
  the global key, counted as usual, so a bad user key never skips a
  guardrail or makes it fail open; if that fails too, the error propagates;
- a role call (routing, query) on the user's key fails as itself.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from unittest.mock import AsyncMock

import httpx
import pytest

from adapters.clients.llm import xai as xai_module
from adapters.clients.llm.base import LLM_ROLE_METADATA_KEY
from adapters.clients.llm.xai import XAIClient
from core.dto.clients.llm import LLMRequestDTO
from core.enums import LLMProviderEnum
from core.exceptions.client import (
    ClientAuthenticationError,
    ClientAuthorizationError,
    ClientRateLimitError,
)
from core.exceptions.credentials import LLMCredentialMissingError
from core.request_context import bind_request_context
from core.token_usage import LLMCallTokenUsageDTO, install_token_usage_sink
from core.usage import usage_scope
from tests.builders.adapters.clients.llm import build_llm_request
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore

BASE_URL = "https://api.x.ai/v1"
USER_KEY = "xai-user-key-UUUU"
GLOBAL_KEY = "xai-global-key-GGGG"

_OK = {
    "id": "c",
    "model": "grok-4.7",
    "choices": [
        {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}
    ],
    "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
}


@pytest.fixture
def events() -> Iterator[list[LLMCallTokenUsageDTO]]:
    recorded: list[LLMCallTokenUsageDTO] = []
    install_token_usage_sink(recorded.append)
    try:
        yield recorded
    finally:
        install_token_usage_sink(None)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(xai_module.asyncio, "sleep", AsyncMock())


class _Provider:
    """Answers per key: ``refuse`` maps a key to the status it gets."""

    def __init__(self, refuse: dict[str, int]) -> None:
        self.refuse = refuse
        self.keys: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        key = request.headers["Authorization"].removeprefix("Bearer ")
        self.keys.append(key)
        status = self.refuse.get(key)
        if status is not None:
            return httpx.Response(status, json={"error": {"message": "no"}})
        return httpx.Response(200, json=_OK)


def _client(provider: _Provider, *, global_key: str | None = GLOBAL_KEY) -> XAIClient:
    store = StaticCredentialStore(
        {LLMProviderEnum.XAI: global_key} if global_key is not None else {},
        user_keys={LLMProviderEnum.XAI: USER_KEY},
    )
    client = XAIClient(credentials=store, model="grok-4.7", base_url=BASE_URL, timeout_s=10)
    client._http = httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(provider))
    return client


def _request(role: str | None = None) -> LLMRequestDTO:
    return build_llm_request(metadata={LLM_ROLE_METADATA_KEY: role} if role is not None else None)


@pytest.fixture
def as_user() -> Iterator[None]:
    with bind_request_context(request_id="req-own-key") as context:
        context.user_id = "user_a"
        yield


async def test_an_own_key_call_is_recorded_but_not_counted(as_user, events) -> None:
    client = _client(_Provider({}))

    with usage_scope() as meter:
        await client.generate(request=_request("query"))

    (event,) = events
    assert (event.key_source, event.status, event.total_tokens) == ("user", "ok", 120)
    assert meter.total_tokens == 120
    assert meter.quota_tokens == 0


async def test_a_global_key_call_is_counted(events) -> None:
    client = _client(_Provider({}))

    with bind_request_context() as context, usage_scope() as meter:
        context.user_id = None
        await client.generate(request=_request("query"))

    (event,) = events
    assert event.key_source == "global"
    assert meter.quota_tokens == 120


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, ClientAuthenticationError),
        (403, ClientAuthorizationError),
        (429, ClientRateLimitError),
    ],
)
async def test_an_internal_call_refused_on_the_users_key_is_retried_on_the_global_key(
    as_user, events, status: int, error: type[Exception]
) -> None:
    provider = _Provider({USER_KEY: status})
    client = _client(provider)

    with usage_scope() as meter:
        response = await client.generate(request=_request())

    assert response.content == "ok"
    assert provider.keys[-1] == GLOBAL_KEY
    assert set(provider.keys[:-1]) == {USER_KEY}
    # One event per attempt, each with its key; the retry counts.
    assert [(e.key_source, e.status, e.role) for e in events] == [
        ("user", "error", "internal"),
        ("global", "ok", "internal"),
    ]
    assert meter.quota_tokens == 120


async def test_an_internal_call_refused_on_both_keys_fails_and_is_not_swallowed(
    as_user, events
) -> None:
    """A guardrail's judge then fails as itself: never skipped, never passed."""

    provider = _Provider({USER_KEY: 401, GLOBAL_KEY: 401})
    client = _client(provider)

    with pytest.raises(ClientAuthenticationError):
        await client.generate(request=_request())

    assert provider.keys == [USER_KEY, GLOBAL_KEY]
    assert [(e.key_source, e.status) for e in events] == [("user", "error"), ("global", "error")]


async def test_an_internal_call_with_no_global_key_fails_without_a_second_provider_call(
    as_user, events
) -> None:
    provider = _Provider({USER_KEY: 401})
    client = _client(provider, global_key=None)

    with pytest.raises(LLMCredentialMissingError):
        await client.generate(request=_request())

    assert provider.keys == [USER_KEY]


@pytest.mark.parametrize("role", ["routing", "query"])
async def test_a_role_call_refused_on_the_users_key_is_not_retried(
    as_user, events, role: str
) -> None:
    provider = _Provider({USER_KEY: 401})
    client = _client(provider)

    with pytest.raises(ClientAuthenticationError):
        await client.generate(request=_request(role))

    assert provider.keys == [USER_KEY]
    assert [(e.key_source, e.role) for e in events] == [("user", role)]


async def test_a_refusal_on_the_global_key_is_not_retried(events) -> None:
    provider = _Provider({GLOBAL_KEY: 401})
    client = _client(provider)

    with bind_request_context() as context, pytest.raises(ClientAuthenticationError):
        context.user_id = None
        await client.generate(request=_request())

    assert provider.keys == [GLOBAL_KEY]


async def test_a_stream_records_the_key_it_used(as_user, events) -> None:
    def stream(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["stream"] is True
        body = (
            'data: {"choices":[{"index":0,"delta":{"content":"ok"}}]}\n\n'
            'data: {"choices":[],"usage":{"prompt_tokens":5,"completion_tokens":1,'
            '"total_tokens":6}}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    client = _client(_Provider({}))
    client._http = httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(stream))

    chunks = [chunk async for chunk in client.stream(request=_request("query"))]

    assert chunks
    (event,) = events
    assert (event.key_source, event.status) == ("user", "ok")
