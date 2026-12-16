"""
Memory extraction runs as a detached task the turn starts
(MemoryExtractionScheduler.schedule), so it copies the turn's request
context: its LLM calls are the user's, made with the provider's shared key,
and count toward the user's quota like any remote call.
"""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest

from adapters.clients.llm.xai import XAIClient
from application.services.user_memory_extraction import MemoryExtractionScheduler
from core.enums import LLMProviderEnum
from core.quota import counts_toward_quota
from core.request_context import bind_request_context
from core.token_usage import LLMCallTokenUsageDTO, install_token_usage_sink
from tests.builders.adapters.clients.llm import build_llm_request
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore

BASE_URL = "https://api.x.ai/v1"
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


def _client() -> tuple[XAIClient, list[str]]:
    keys: list[str] = []

    def provider(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers["Authorization"].removeprefix("Bearer "))
        return httpx.Response(200, json=_OK)

    store = StaticCredentialStore({LLMProviderEnum.XAI: GLOBAL_KEY})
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


async def test_extraction_is_the_users_call_on_the_shared_key_and_counts(events) -> None:
    client, keys = _client()

    await _schedule_from_a_turn(client)

    assert keys == [GLOBAL_KEY]
    (event,) = events
    assert (event.user_id, event.request_id, event.key_source) == ("user_a", "req-turn", "global")
    assert counts_toward_quota(provider=event.provider, user_id=event.user_id)
