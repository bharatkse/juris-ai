"""
GroqClient reads its API key from the CredentialStore on every call and
sets it on the request through an httpx hook: the client holds no key,
the SDK only ever sees a placeholder, and the SDK's debug logging
(GROQ_LOG=debug logs request options, headers included) never sees it.
"""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from adapters.clients.llm.groq import PLACEHOLDER_API_KEY, GroqClient
from core.enums import LLMProviderEnum
from core.exceptions.credentials import LLMCredentialMissingError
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
