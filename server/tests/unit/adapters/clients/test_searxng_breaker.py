"""
SearXNG fails fast: a per-search timeout capped by the request deadline,
"every requested engine unresponsive" counted as a failure, and a circuit
breaker that skips SearXNG after repeated failures.
"""

from __future__ import annotations

import httpx
import pytest

from adapters.clients.search_engine.searxng import SearxngClient
from core.deadline import deadline_within
from core.exceptions.client import ClientConnectionError

pytestmark = pytest.mark.asyncio

ENGINES = ("google", "bing", "yahoo")


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _client(handler, clock: _Clock) -> tuple[SearxngClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    client = SearxngClient(
        base_url="http://searxng:8080",
        timeout_seconds=4.0,
        circuit_failures=2,
        circuit_open_seconds=60,
        clock=clock,
    )
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(record))
    return client, seen


def _all_engines_down(_: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "results": [],
            "unresponsive_engines": [
                ["google", "access denied"],
                ["bing", "timeout"],
                ["yahoo", "HTTP error"],
            ],
        },
    )


async def test_repeated_engine_failures_open_the_circuit() -> None:
    clock = _Clock()
    client, seen = _client(_all_engines_down, clock)

    for _ in range(2):
        assert await client.search(query="article 21", engines=ENGINES) == []

    with pytest.raises(ClientConnectionError, match="circuit is open"):
        await client.search(query="article 21", engines=ENGINES)
    assert len(seen) == 2

    clock.now += 61
    await client.search(query="article 21", engines=ENGINES)
    assert len(seen) == 3


async def test_a_partial_engine_outage_is_not_a_failure() -> None:
    def partial(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [{"url": "https://example.org", "title": "t", "content": "c"}],
                "unresponsive_engines": [["google", "access denied"]],
            },
        )

    clock = _Clock()
    client, seen = _client(partial, clock)

    for _ in range(4):
        results = await client.search(query="q", engines=ENGINES)
        assert len(results) == 1
    assert len(seen) == 4


async def test_no_request_is_made_when_the_deadline_has_passed() -> None:
    clock = _Clock()
    client, seen = _client(_all_engines_down, clock)

    with deadline_within(-1), pytest.raises(ClientConnectionError, match="no time left"):
        await client.search(query="q", engines=ENGINES)
    assert seen == []
