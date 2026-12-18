"""
XAIClient (adapters/clients/llm/xai.py) against a mocked HTTP transport:
completions, structured output, streaming, retries within the deadline,
error mapping, and the per-request API key.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import httpx
import pytest

from adapters.clients.llm import xai as xai_module
from adapters.clients.llm.http_timeouts import LLMHTTPTimeouts
from adapters.clients.llm.xai import XAIClient
from core.enums import LLMProviderEnum
from core.exceptions.client import (
    ClientAuthenticationError,
    ClientAuthorizationError,
    ClientConnectionError,
    ClientInvalidResponseError,
    ClientProviderError,
    ClientRateLimitError,
    ClientRequestTooLargeError,
    ClientServiceUnavailableError,
    ClientTimeoutError,
)
from core.exceptions.credentials import LLMCredentialMissingError
from core.llm_models import ListedModel
from tests.builders.adapters.clients.llm import build_llm_request
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore

BASE_URL = "https://api.x.ai/v1"
KEY = "xai-test-key-9999"
MODEL = "grok-test"


def _completion(content: str = "hello", **extra: object) -> dict[str, object]:
    return {
        "id": "cmpl-1",
        "model": MODEL,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
        **extra,
    }


class _Server:
    """Answers each request with the next queued response, recording requests."""

    def __init__(self, *responses: httpx.Response | Exception) -> None:
        self._responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        response = self._responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    @property
    def bodies(self) -> list[dict[str, object]]:
        return [json.loads(request.content) for request in self.requests]


def _client(server: Callable[[httpx.Request], httpx.Response], store=None) -> XAIClient:
    client = XAIClient(
        credentials=store or StaticCredentialStore({LLMProviderEnum.XAI: KEY}),
        model=MODEL,
        base_url=BASE_URL,
    )
    client._http = httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(server))
    return client


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    sleep = AsyncMock()
    monkeypatch.setattr(xai_module.asyncio, "sleep", sleep)
    return sleep


# -- completions ---------------------------------------------------------------


async def test_generate_posts_an_openai_style_request_and_parses_the_answer() -> None:
    server = _Server(httpx.Response(200, json=_completion()))
    client = _client(server)

    response = await client.generate(request=build_llm_request())

    request = server.requests[0]
    assert request.url == f"{BASE_URL}/chat/completions"
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    body = server.bodies[0]
    assert body["model"] == MODEL
    assert body["messages"][0]["role"] in {"system", "user"}
    assert "stream" not in body
    assert response.content == "hello"
    assert response.provider == "xai"
    assert response.model == MODEL
    assert response.finish_reason == "stop"
    assert response.usage is not None and response.usage.total_tokens == 7


async def test_structured_output_sends_the_json_schema() -> None:
    server = _Server(httpx.Response(200, json=_completion(content='{"answer": "yes"}')))
    client = _client(server)

    from pydantic import BaseModel

    class Answer(BaseModel):
        answer: str

    result = await client.generate_structured(request=build_llm_request(), response_model=Answer)

    assert result.answer == "yes"
    assert server.bodies[0]["response_format"]["type"] == "json_schema"
    assert server.bodies[0]["response_format"]["json_schema"]["name"] == "Answer"


async def test_an_empty_completion_is_an_invalid_response() -> None:
    client = _client(_Server(httpx.Response(200, json=_completion(content="  "))))

    with pytest.raises(ClientInvalidResponseError):
        await client.generate(request=build_llm_request())


async def test_a_body_without_choices_is_an_invalid_response() -> None:
    client = _client(_Server(httpx.Response(200, json={"id": "x"})))

    with pytest.raises(ClientInvalidResponseError):
        await client.generate(request=build_llm_request())


# -- streaming -----------------------------------------------------------------


def _sse(*events: dict[str, object] | str) -> httpx.Response:
    lines = [": keep-alive"]
    for event in events:
        data = event if isinstance(event, str) else json.dumps(event)
        lines.append(f"data: {data}")
        lines.append("")
    return httpx.Response(
        200, content="\n".join(lines).encode(), headers={"content-type": "text/event-stream"}
    )


def _delta(content: str | None, finish_reason: str | None = None) -> dict[str, object]:
    return {
        "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": finish_reason}]
    }


async def test_stream_yields_chunks_until_done() -> None:
    server = _Server(
        _sse(_delta("Sec"), {"choices": []}, _delta("tion"), _delta(None, "stop"), "[DONE]")
    )
    client = _client(server)

    chunks = [chunk async for chunk in client.stream(request=build_llm_request())]

    assert [chunk.content for chunk in chunks] == ["Sec", "tion", ""]
    assert [chunk.is_final for chunk in chunks] == [False, False, True]
    assert chunks[-1].finish_reason == "stop"
    assert server.bodies[0]["stream"] is True
    assert server.requests[0].headers["Authorization"] == f"Bearer {KEY}"


# -- transport timeouts ----------------------------------------------------------


def _timeout(request: httpx.Request) -> dict[str, float]:
    return dict(request.extensions["timeout"])


async def test_each_call_carries_its_transport_timeouts() -> None:
    """Per request, not the client's: connect 10 s, read 90 s; a stream's read is its idle gap."""

    server = _Server(httpx.Response(200, json=_completion()), _sse(_delta("ok", "stop")))
    client = _client(server)

    await client.generate(request=build_llm_request())
    _ = [chunk async for chunk in client.stream(request=build_llm_request())]

    generate, stream = server.requests
    assert _timeout(generate) == {"connect": 10.0, "read": 90.0, "write": 10.0, "pool": 10.0}
    assert _timeout(stream) == {"connect": 10.0, "read": 30.0, "write": 10.0, "pool": 10.0}


async def test_configured_transport_timeouts_are_applied_per_call() -> None:
    server = _Server(httpx.Response(200, json=_completion()))
    client = XAIClient(
        credentials=StaticCredentialStore({LLMProviderEnum.XAI: KEY}),
        model=MODEL,
        base_url=BASE_URL,
        timeouts=LLMHTTPTimeouts(connect_s=3.0, read_s=45.0, stream_idle_s=12.0),
    )
    client._http = httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(server))

    await client.generate(request=build_llm_request())

    assert _timeout(server.requests[0]) == {"connect": 3.0, "read": 45.0, "write": 3.0, "pool": 3.0}


async def test_a_stream_that_fails_to_open_is_retried(no_sleep: AsyncMock) -> None:
    server = _Server(httpx.Response(503, json={"error": "busy"}), _sse(_delta("ok", "stop")))
    client = _client(server)

    chunks = [chunk async for chunk in client.stream(request=build_llm_request())]

    assert [chunk.content for chunk in chunks] == ["ok"]
    assert len(server.requests) == 2


async def test_a_malformed_stream_chunk_is_an_invalid_response() -> None:
    client = _client(_Server(_sse("{not json")))

    with pytest.raises(ClientInvalidResponseError):
        async for _ in client.stream(request=build_llm_request()):
            pass


async def test_a_stream_error_status_is_mapped(no_sleep: AsyncMock) -> None:
    client = _client(_Server(httpx.Response(401, json={"error": "Incorrect API key xai-te***99"})))

    with pytest.raises(ClientAuthenticationError):
        async for _ in client.stream(request=build_llm_request()):
            pass


# -- retries -------------------------------------------------------------------


async def test_a_rate_limit_waits_the_retry_after_then_succeeds(no_sleep: AsyncMock) -> None:
    server = _Server(
        httpx.Response(429, json={"error": "slow down"}, headers={"retry-after": "2"}),
        httpx.Response(200, json=_completion()),
    )
    client = _client(server)

    response = await client.generate(request=build_llm_request())

    assert response.content == "hello"
    no_sleep.assert_awaited_once_with(2.0)


async def test_retries_stop_after_the_budget(no_sleep: AsyncMock) -> None:
    server = _Server(*(httpx.Response(500, json={"error": "down"}) for _ in range(3)))
    client = _client(server)

    with pytest.raises(ClientServiceUnavailableError):
        await client.generate(request=build_llm_request())

    assert len(server.requests) == 3


async def test_a_connect_failure_is_retried(no_sleep: AsyncMock) -> None:
    server = _Server(httpx.ConnectError("refused"), httpx.Response(200, json=_completion()))
    client = _client(server)

    assert (await client.generate(request=build_llm_request())).content == "hello"


async def test_a_read_timeout_is_not_retried(no_sleep: AsyncMock) -> None:
    server = _Server(httpx.ReadTimeout("slow"))
    client = _client(server)

    with pytest.raises(ClientTimeoutError):
        await client.generate(request=build_llm_request())

    assert len(server.requests) == 1


# -- error mapping -------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, ClientAuthenticationError),
        (403, ClientAuthorizationError),
        (404, ClientProviderError),
        (400, ClientProviderError),
        (413, ClientRequestTooLargeError),
    ],
)
async def test_status_codes_map_to_client_errors(status: int, error: type[Exception]) -> None:
    server = _Server(httpx.Response(status, json={"error": "nope"}))
    client = _client(server)

    with pytest.raises(error):
        await client.generate(request=build_llm_request())

    assert len(server.requests) == 1


async def test_a_429_after_the_budget_is_a_rate_limit(no_sleep: AsyncMock) -> None:
    client = _client(_Server(*(httpx.Response(429, json={}) for _ in range(3))))

    with pytest.raises(ClientRateLimitError):
        await client.generate(request=build_llm_request())


async def test_a_transport_failure_after_the_budget_is_a_connection_error(
    no_sleep: AsyncMock,
) -> None:
    client = _client(_Server(*(httpx.ConnectError("refused") for _ in range(3))))

    with pytest.raises(ClientConnectionError):
        await client.generate(request=build_llm_request())


async def test_an_auth_error_keeps_none_of_the_providers_body() -> None:
    echoed = "Incorrect API key provided: xai-te***99"
    client = _client(_Server(httpx.Response(401, json={"error": echoed})))

    with pytest.raises(ClientAuthenticationError) as caught:
        await client.generate(request=build_llm_request())

    assert echoed not in str(caught.value)
    assert "xai-te" not in caught.value.message


# -- credentials ---------------------------------------------------------------


async def test_each_call_reads_the_key_again() -> None:
    store = StaticCredentialStore({LLMProviderEnum.XAI: KEY})
    server = _Server(
        httpx.Response(200, json=_completion()), httpx.Response(200, json=_completion())
    )
    client = _client(server, store)

    await client.generate(request=build_llm_request())
    store.keys[LLMProviderEnum.XAI] = "xai-rotated-0000"
    await client.generate(request=build_llm_request())

    assert [r.headers["Authorization"] for r in server.requests] == [
        f"Bearer {KEY}",
        "Bearer xai-rotated-0000",
    ]
    assert KEY not in repr(vars(client))
    assert "Authorization" not in client._http.headers


async def test_a_missing_key_raises_before_any_request() -> None:
    server = _Server()
    client = _client(server, StaticCredentialStore())

    with pytest.raises(LLMCredentialMissingError):
        await client.generate(request=build_llm_request())

    assert server.requests == []


# -- reasoning and non-reasoning models -----------------------------------------


def _model_client(server: _Server, model: str) -> XAIClient:
    client = _client(server)
    client._model = model
    return client


@pytest.mark.parametrize("model", ["grok-4.20-0309-reasoning", "grok-4.20-0309-non-reasoning"])
async def test_the_answer_is_the_content_and_the_reasoning_trace_is_dropped(model: str) -> None:
    trace = "First, consider the user's contract clause 4..."
    completion = _completion(content='{"answer": "yes"}')
    completion["choices"][0]["message"]["reasoning_content"] = trace  # type: ignore[index]
    completion["usage"]["completion_tokens_details"] = {"reasoning_tokens": 40}  # type: ignore[index]
    server = _Server(httpx.Response(200, json=completion))
    client = _model_client(server, model)

    from pydantic import BaseModel

    class Answer(BaseModel):
        answer: str

    result = await client.generate_structured(
        request=build_llm_request(max_tokens=300), response_model=Answer
    )

    assert result.answer == "yes"
    body = server.bodies[0]
    assert body["model"] == model
    assert body["response_format"]["type"] == "json_schema"
    # max_tokens is deprecated for reasoning models; the cap is on visible output.
    assert body["max_completion_tokens"] == 300
    assert "max_tokens" not in body
    # Rejected by reasoning models: never sent.
    assert not {"stop", "presence_penalty", "frequency_penalty"} & body.keys()


async def test_a_reasoning_model_s_stream_skips_reasoning_only_chunks() -> None:
    reasoning = {
        "choices": [
            {"index": 0, "delta": {"reasoning_content": "thinking..."}, "finish_reason": None}
        ]
    }
    role_only = {"choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]}
    server = _Server(
        _sse(role_only, reasoning, reasoning, _delta("Yes"), _delta(None, "stop"), "[DONE]")
    )
    client = _model_client(server, "grok-4.20-0309-reasoning")

    chunks = [chunk async for chunk in client.stream(request=build_llm_request())]

    assert [chunk.content for chunk in chunks] == ["Yes", ""]
    assert "thinking" not in "".join(chunk.content for chunk in chunks)


async def test_structured_output_a_model_rejects_is_a_clean_provider_error() -> None:
    """
    xAI's docs don't confirm json_schema on chat completions for every
    model; a 400 for it is a ClientProviderError with no body, never a 500.
    """

    rejected = {"error": "response_format json_schema is not supported for this model"}
    client = _model_client(_Server(httpx.Response(400, json=rejected)), "grok-4.3")

    from pydantic import BaseModel

    class Answer(BaseModel):
        answer: str

    with pytest.raises(ClientProviderError) as caught:
        await client.generate_structured(request=build_llm_request(), response_model=Answer)

    assert "json_schema" not in caught.value.message
    assert caught.value.provider_detail is not None
    assert caught.value.provider_detail.status_code == 400


@pytest.mark.parametrize("effort", ["low", None])
async def test_reasoning_effort_is_in_the_body_only_when_set(effort: str | None) -> None:
    from dataclasses import replace

    server = _Server(httpx.Response(200, json=_completion()))
    request = build_llm_request()
    request = replace(request, inference=replace(request.inference, reasoning_effort=effort))

    await _client(server).generate(request=request)

    assert server.bodies[0].get("reasoning_effort") == effort
    assert ("reasoning_effort" in server.bodies[0]) is (effort is not None)


# -- model list (key test, model check) ------------------------------------------------------------


async def test_listing_gets_the_models_and_their_dates_with_the_stores_key() -> None:
    server = _Server(
        httpx.Response(
            200,
            json={
                "object": "list",
                "data": [{"id": "grok-4.7", "created": 1_754_000_000}, {"id": "grok-4.5"}],
            },
        )
    )
    assert await _client(server).list_models() == [
        ListedModel(model="grok-4.7", created_at=datetime.fromtimestamp(1_754_000_000, tz=UTC)),
        ListedModel(model="grok-4.5"),
    ]

    (request,) = server.requests
    assert (request.method, request.url.path) == ("GET", "/v1/models")
    assert request.headers["Authorization"] == f"Bearer {KEY}"


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, ClientAuthenticationError),
        (403, ClientAuthorizationError),
        (429, ClientRateLimitError),
    ],
)
async def test_a_failed_listing_is_mapped_and_not_retried(
    status: int, error: type[Exception], caplog
) -> None:
    server = _Server(httpx.Response(status, json={"error": f"key {KEY} rejected"}))
    with pytest.raises(error) as exc:
        await _client(server).list_models()
    assert len(server.requests) == 1
    assert exc.value.__cause__ is None
    assert KEY not in caplog.text


async def test_listing_without_a_key_sends_nothing() -> None:
    server = _Server()
    with pytest.raises(LLMCredentialMissingError):
        await _client(server, StaticCredentialStore()).list_models()
    assert server.requests == []
