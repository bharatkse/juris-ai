"""
Groq 413 / 429 handling: a token-cap rejection is a typed error with the
provider's numbers, and a 429 is retried only when retry-after fits in
the request deadline.
"""

from __future__ import annotations

import time
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from groq import APIStatusError, RateLimitError

from adapters.clients.llm import groq as groq_module
from adapters.clients.llm.groq import GroqClient
from core.deadline import deadline_within
from core.exceptions.client import ClientRateLimitError, ClientRequestTooLargeError
from tests.builders.adapters.clients.llm import build_llm_request

pytestmark = pytest.mark.asyncio

TOO_LARGE_MESSAGE = (
    "Error code: 413 - {'error': {'message': 'Request too large for model "
    "`openai/gpt-oss-120b` in organization `org_x` service tier `on_demand` on "
    "tokens per minute (TPM): Limit 8000, Requested 8882, please reduce your "
    "message size and try again.', 'type': 'tokens', 'code': 'rate_limit_exceeded'}}"
)


def _response(status: int, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(
        status,
        headers=headers or {},
        request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
    )


def _client(create: AsyncMock) -> GroqClient:
    client = GroqClient(api_key="test", model="openai/gpt-oss-120b")
    sdk = MagicMock()
    sdk.chat.completions.create = create
    client._client = sdk
    return client


def _ok() -> MagicMock:
    completion = MagicMock()
    completion.choices = [MagicMock(message=MagicMock(content="ok"), finish_reason="stop")]
    completion.usage = MagicMock(prompt_tokens=1, completion_tokens=1, total_tokens=2)
    completion.id = "r"
    completion.model = "openai/gpt-oss-120b"
    return completion


async def test_a_413_is_a_typed_error_carrying_requested_and_limit() -> None:
    create = AsyncMock(
        side_effect=APIStatusError(TOO_LARGE_MESSAGE, response=_response(413), body={})
    )

    with pytest.raises(ClientRequestTooLargeError) as raised:
        await _client(create).generate(request=build_llm_request())

    assert raised.value.requested == 8882
    assert raised.value.limit == 8000
    create.assert_awaited_once()  # never retried as-is


async def test_a_429_whose_request_exceeds_the_limit_is_too_large_not_throttled() -> None:
    create = AsyncMock(
        side_effect=RateLimitError(TOO_LARGE_MESSAGE, response=_response(429), body={})
    )

    with pytest.raises(ClientRequestTooLargeError):
        await _client(create).generate(request=build_llm_request())

    create.assert_awaited_once()


async def test_a_429_retry_after_longer_than_the_deadline_fails_at_once(monkeypatch) -> None:
    sleep = AsyncMock()
    monkeypatch.setattr(groq_module.asyncio, "sleep", sleep)
    create = AsyncMock(
        side_effect=RateLimitError(
            "Rate limit reached: Limit 8000, Used 7000, Requested 2000",
            response=_response(429, {"retry-after": "19"}),
            body={},
        )
    )

    started = time.monotonic()
    with deadline_within(10.0), pytest.raises(ClientRateLimitError):
        await _client(create).generate(request=build_llm_request())

    assert time.monotonic() - started < 2
    sleep.assert_not_awaited()
    create.assert_awaited_once()


async def test_a_429_retry_after_within_the_deadline_is_honored_once(monkeypatch) -> None:
    sleep = AsyncMock()
    monkeypatch.setattr(groq_module.asyncio, "sleep", sleep)
    create = AsyncMock(
        side_effect=[
            RateLimitError(
                "Rate limit reached",
                response=_response(429, {"retry-after": "2"}),
                body={},
            ),
            _ok(),
        ]
    )

    with deadline_within(30.0):
        response = await _client(create).generate(request=build_llm_request())

    assert response.content == "ok"
    sleep.assert_awaited_once_with(2.0)
    assert create.await_count == 2


async def test_the_sdk_itself_does_not_retry() -> None:
    client = GroqClient(api_key="test", model="openai/gpt-oss-120b")

    assert client._client.max_retries == 0
