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
from groq import APIStatusError, APITimeoutError, BadRequestError, RateLimitError

from adapters.clients.llm import groq as groq_module
from adapters.clients.llm.groq import GroqClient
from core.deadline import deadline_within
from core.enums import LLMProviderEnum
from core.exceptions.client import (
    ClientProviderError,
    ClientRateLimitError,
    ClientRequestTooLargeError,
    ClientTimeoutError,
)
from tests.builders.adapters.clients.llm import build_llm_request
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore

pytestmark = pytest.mark.asyncio

_STORE = StaticCredentialStore({LLMProviderEnum.GROQ: "test"})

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
    client = GroqClient(credentials=_STORE, model="openai/gpt-oss-120b")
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
    client = GroqClient(credentials=_STORE, model="openai/gpt-oss-120b")

    assert client._client.max_retries == 0


# Seen on the dev stack, 2026-12-06: each of these ended a chat turn with
# "the model provider took too long" or "is unavailable".


def _timeout(cause: Exception) -> APITimeoutError:
    """The SDK's APITimeoutError, raised from the httpx error as the SDK does."""

    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    try:
        try:
            raise cause
        except Exception as inner:
            raise APITimeoutError(request=request) from inner
    except APITimeoutError as outer:
        return outer


JSON_VALIDATE_FAILED = (
    "Error code: 400 - {'error': {'message': \"Failed to generate JSON. Please adjust "
    "your prompt. See 'failed_generation' for more details.\", 'type': "
    "'invalid_request_error', 'code': 'json_validate_failed'}}"
)


async def test_a_connect_timeout_is_retried_since_no_request_was_sent(monkeypatch) -> None:
    sleep = AsyncMock()
    monkeypatch.setattr(groq_module.asyncio, "sleep", sleep)
    create = AsyncMock(side_effect=[_timeout(httpx.ConnectTimeout("connect")), _ok()])

    with deadline_within(30.0):
        response = await _client(create).generate(request=build_llm_request())

    assert response.content == "ok"
    assert create.await_count == 2


async def test_a_read_timeout_is_not_retried(monkeypatch) -> None:
    # The request may have been processed (and billed): not repeated.
    monkeypatch.setattr(groq_module.asyncio, "sleep", AsyncMock())
    create = AsyncMock(side_effect=_timeout(httpx.ReadTimeout("read")))

    with deadline_within(30.0), pytest.raises(ClientTimeoutError):
        await _client(create).generate(request=build_llm_request())

    create.assert_awaited_once()


OUTPUT_PARSE_FAILED = (
    "Error code: 400 - {'error': {'message': \"Failed to generate JSON. Please adjust your "
    "prompt. See 'failed_generation' for more details.\", 'type': 'invalid_request_error', "
    "'code': 'output_parse_failed', 'failed_generation': ''}}"
)


@pytest.mark.parametrize("message", [JSON_VALIDATE_FAILED, OUTPUT_PARSE_FAILED])
async def test_a_failed_generation_is_retried_at_once(monkeypatch, message: str) -> None:
    sleep = AsyncMock()
    monkeypatch.setattr(groq_module.asyncio, "sleep", sleep)
    create = AsyncMock(
        side_effect=[
            BadRequestError(message, response=_response(400), body={}),
            _ok(),
        ]
    )

    with deadline_within(30.0):
        response = await _client(create).generate(request=build_llm_request())

    assert response.content == "ok"
    sleep.assert_awaited_once_with(0.0)
    assert create.await_count == 2


async def test_another_400_is_not_retried(monkeypatch) -> None:
    monkeypatch.setattr(groq_module.asyncio, "sleep", AsyncMock())
    create = AsyncMock(
        side_effect=BadRequestError(
            "Error code: 400 - {'error': {'code': 'invalid_request'}}",
            response=_response(400),
            body={},
        )
    )

    with deadline_within(30.0), pytest.raises(ClientProviderError):
        await _client(create).generate(request=build_llm_request())

    create.assert_awaited_once()


async def test_a_connect_timeout_with_no_time_left_is_not_retried(monkeypatch) -> None:
    sleep = AsyncMock()
    monkeypatch.setattr(groq_module.asyncio, "sleep", sleep)
    create = AsyncMock(side_effect=_timeout(httpx.ConnectTimeout("connect")))

    with deadline_within(2.0), pytest.raises(ClientTimeoutError):
        await _client(create).generate(request=build_llm_request())

    sleep.assert_not_awaited()
    create.assert_awaited_once()


@pytest.mark.parametrize("effort", ["high", None])
async def test_reasoning_effort_is_passed_to_the_sdk_only_when_set(effort: str | None) -> None:
    from dataclasses import replace

    create = AsyncMock(return_value=_ok())
    request = build_llm_request()
    request = replace(request, inference=replace(request.inference, reasoning_effort=effort))

    await _client(create).generate(request=request)

    kwargs = create.await_args.kwargs
    assert ("reasoning_effort" in kwargs) is (effort is not None)
    assert kwargs.get("reasoning_effort") == effort
