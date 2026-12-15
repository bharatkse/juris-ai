"""
Memory extraction runs as a detached task the turn starts
(MemoryExtractionScheduler.schedule), so it copies the turn's request
context: its LLM calls are the user's, and follow the own-key rules of any
internal call (review decision B, rule 2) — the user's own key, not counted
toward the quota; refused, once more on the global key, counted.
"""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest

from adapters.clients.llm.xai import XAIClient
from application.services.user_memory_extraction import MemoryExtractionScheduler
from core.enums import LLMProviderEnum
from core.request_context import bind_request_context
from core.token_usage import LLMCallTokenUsageDTO, install_token_usage_sink
from tests.builders.adapters.clients.llm import build_llm_request
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore

BASE_URL = "https://api.x.ai/v1"
USER_KEY = "xai-user-key-UUUU"
GLOBAL_KEY = "xai-global-key-GGGG"
_OK = {
    "id": "c",
    "model": "grok-4.7",
    "choices": [
        {"index": 0, "message": {"role": "assistant", "content": "{}"}, "finish_reason": "stop"}
    ],
    "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
}


@pytest.fixture
def events() -> Iterator[list[LLMCallTokenUsageDTO]]:
    recorded: list[LLMCallTokenUsageDTO] = []
    install_token_usage_sink(recorded.append)
    try:
        yield recorded
    finally:
        install_token_usage_sink(None)


class _Extractor:
    """Stands in for UserMemoryExtractor: one internal LLM call."""

    def __init__(self, client: XAIClient) -> None:
        self._client = client

    async def run(self, *, user_id: str, conversation_id: str) -> None:
        await self._client.generate(request=build_llm_request())


def _client(refuse_user_key: bool) -> tuple[XAIClient, list[str]]:
    keys: list[str] = []

    def provider(request: httpx.Request) -> httpx.Response:
        key = request.headers["Authorization"].removeprefix("Bearer ")
        keys.append(key)
        if refuse_user_key and key == USER_KEY:
            return httpx.Response(401, json={"error": {"message": "no"}})
        return httpx.Response(200, json=_OK)

    store = StaticCredentialStore(
        {LLMProviderEnum.XAI: GLOBAL_KEY}, user_keys={LLMProviderEnum.XAI: USER_KEY}
    )
    client = XAIClient(credentials=store, model="grok-4.7", base_url=BASE_URL, timeout_s=10)
    client._http = httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(provider))
    return client, keys


async def _schedule_from_a_turn(client: XAIClient) -> None:
    scheduler = MemoryExtractionScheduler(extractor=_Extractor(client))  # type: ignore[arg-type]
    with bind_request_context(request_id="req-turn", conversation_id="conv_1") as context:
        context.user_id = "user_a"
        scheduler.schedule(user_id="user_a", conversation_id="conv_1")
    # The turn's context is gone; the task kept its copy.
    await scheduler.drain()


async def test_extraction_uses_the_users_own_key_and_is_not_counted(events) -> None:
    client, keys = _client(refuse_user_key=False)

    await _schedule_from_a_turn(client)

    assert keys == [USER_KEY]
    (event,) = events
    assert (event.user_id, event.request_id, event.key_source) == ("user_a", "req-turn", "user")


async def test_extraction_refused_on_the_users_key_retries_on_the_global_key(events) -> None:
    client, keys = _client(refuse_user_key=True)

    await _schedule_from_a_turn(client)

    assert keys == [USER_KEY, GLOBAL_KEY]
    assert [(e.user_id, e.key_source, e.status) for e in events] == [
        ("user_a", "user", "error"),
        ("user_a", "global", "ok"),
    ]
