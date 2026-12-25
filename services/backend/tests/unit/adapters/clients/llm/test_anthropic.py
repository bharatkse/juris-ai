"""
AnthropicClient (adapters/clients/llm/anthropic.py) against a mocked HTTP
transport: the Messages API request shape (model, max_tokens, system,
output_config.effort only when set, structured output), answer and usage
parsing, the structured-output schema adaptation and its decoding,
streaming, retries within the deadline, error mapping, truncation and
refusal, the per-request API key, and the model list.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import BaseModel, ConfigDict, Field

from adapters.clients.llm import anthropic as anthropic_module
from adapters.clients.llm.anthropic import (
    API_VERSION,
    AnthropicClient,
    anthropic_schema,
    decode_structured,
)
from agentic.decisions.schemas import AgentDecision
from core.dto.clients.llm import LLMMessageDTO
from core.enums import LLMProviderEnum, MessageRoleEnum
from core.exceptions.client import (
    ClientAuthenticationError,
    ClientAuthorizationError,
    ClientConnectionError,
    ClientInvalidResponseError,
    ClientOutputTruncatedError,
    ClientProviderError,
    ClientRateLimitError,
    ClientRequestTooLargeError,
    ClientServiceUnavailableError,
    ClientTimeoutError,
)
from core.exceptions.credentials import LLMCredentialMissingError
from core.llm_models import ListedModel
from core.models.planning import ExecutionPlanResponseSchema
from tests.builders.adapters.clients.llm import build_llm_request
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore

BASE_URL = "https://api.anthropic.com"
KEY = "sk-ant-test-key-9999"
MODEL = "claude-sonnet-5-6"


def _message(
    *blocks: dict[str, Any],
    stop_reason: str = "end_turn",
    usage: dict[str, Any] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": MODEL,
        "content": list(blocks) or [{"type": "text", "text": "hello"}],
        "stop_reason": stop_reason,
        "usage": usage or {"input_tokens": 5, "output_tokens": 2},
        **extra,
    }


def _text(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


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
    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(request.content) for request in self.requests]


def _client(
    server: Callable[[httpx.Request], httpx.Response],
    store: StaticCredentialStore | None = None,
    **options: Any,
) -> AnthropicClient:
    client = AnthropicClient(
        credentials=store or StaticCredentialStore({LLMProviderEnum.ANTHROPIC: KEY}),
        model=MODEL,
        base_url=BASE_URL,
        **options,
    )
    client._http = httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(server))
    return client


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    sleep = AsyncMock()
    monkeypatch.setattr(anthropic_module.asyncio, "sleep", sleep)
    return sleep


def _request(*, effort: Any = None, max_tokens: int | None = 1024) -> Any:
    from dataclasses import replace

    request = build_llm_request(
        messages=(
            LLMMessageDTO(role=MessageRoleEnum.SYSTEM, content="You are a legal assistant."),
            LLMMessageDTO(role=MessageRoleEnum.SYSTEM, content="Tools: none."),
            LLMMessageDTO(role=MessageRoleEnum.USER, content="What is Article 21?"),
        ),
        max_tokens=max_tokens,
    )
    return replace(request, inference=replace(request.inference, reasoning_effort=effort))


# -- request shape ---------------------------------------------------------------


async def test_generate_posts_a_messages_request_and_parses_the_answer() -> None:
    server = _Server(httpx.Response(200, json=_message(_text("Article 21 protects life."))))
    client = _client(server)

    response = await client.generate(request=_request())

    (request,) = server.requests
    assert request.url.path == "/v1/messages"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert request.headers["anthropic-version"] == API_VERSION
    (body,) = server.bodies
    assert body == {
        "model": MODEL,
        "max_tokens": 1024,
        "messages": [{"role": "user", "content": "What is Article 21?"}],
        "system": [
            {"type": "text", "text": "You are a legal assistant."},
            {"type": "text", "text": "Tools: none."},
        ],
    }
    # No sampling parameters (removed in API version 2026-10-21), no thinking
    # config (adaptive by default), no effort unless set.
    assert response.content == "Article 21 protects life."
    assert (response.provider, response.model, response.finish_reason) == (
        "anthropic",
        MODEL,
        "end_turn",
    )


@pytest.mark.parametrize("effort", [None, "low", "xhigh", "max"])
async def test_output_config_effort_is_sent_only_when_set(effort: str | None) -> None:
    server = _Server(httpx.Response(200, json=_message()))

    await _client(server).generate(request=_request(effort=effort))

    (body,) = server.bodies
    if effort is None:
        assert "output_config" not in body
    else:
        assert body["output_config"] == {"effort": effort}


async def test_a_request_without_a_cap_still_sends_max_tokens() -> None:
    server = _Server(httpx.Response(200, json=_message()))
    await _client(server).generate(request=_request(max_tokens=None))
    assert server.bodies[0]["max_tokens"] == 4096


async def test_prompt_caching_marks_the_last_system_block() -> None:
    server = _Server(httpx.Response(200, json=_message()))
    await _client(server, prompt_caching=lambda: True).generate(request=_request())
    system = server.bodies[0]["system"]
    assert "cache_control" not in system[0]
    assert system[-1]["cache_control"] == {"type": "ephemeral"}


async def test_thinking_blocks_are_skipped_and_usage_is_complete() -> None:
    usage = {
        "input_tokens": 100,
        "output_tokens": 50,
        "cache_read_input_tokens": 2000,
        "cache_creation_input_tokens": 300,
        "output_tokens_details": {"thinking_tokens": 30},
    }
    server = _Server(
        httpx.Response(
            200,
            json=_message(
                {"type": "thinking", "thinking": "", "signature": "sig"},
                _text("answer"),
                usage=usage,
            ),
        )
    )

    response = await _client(server).generate(request=_request())

    assert response.content == "answer"
    assert response.usage is not None
    assert response.usage.prompt_tokens == 2400  # input + cache read + cache write
    assert response.usage.completion_tokens == 50
    assert response.usage.total_tokens == 2450
    assert response.usage.reasoning_tokens == 30
    assert response.usage.cache_read_tokens == 2000
    assert response.usage.cache_write_tokens == 300


async def test_the_llm_call_tokens_line_carries_thinking_and_cache_tokens(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="adapters.clients.llm.base")
    usage = {
        "input_tokens": 10,
        "output_tokens": 5,
        "cache_read_input_tokens": 7,
        "output_tokens_details": {"thinking_tokens": 3},
    }
    server = _Server(httpx.Response(200, json=_message(usage=usage)))

    await _client(server).generate(request=_request(effort="low"))

    (record,) = (r for r in caplog.records if getattr(r, "operation", "") == "llm_call_tokens")
    assert (record.provider, record.model) == ("anthropic", MODEL)
    assert (record.reasoning_tokens, record.cache_read_tokens) == (3, 7)
    assert record.cache_write_tokens is None
    assert record.reasoning_effort == "low"
    assert isinstance(record.duration_ms, int)


async def test_an_empty_answer_is_an_invalid_response() -> None:
    server = _Server(httpx.Response(200, json=_message(_text("  "))))
    with pytest.raises(ClientInvalidResponseError):
        await _client(server).generate(request=_request())


async def test_a_body_without_content_is_an_invalid_response() -> None:
    server = _Server(httpx.Response(200, json={"id": "msg_1"}))
    with pytest.raises(ClientInvalidResponseError):
        await _client(server).generate(request=_request())


# -- structured output ---------------------------------------------------------------


class _Verdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    score: int = Field(ge=0, le=10)
    details: dict[str, Any] = Field(default_factory=dict)


async def test_structured_output_sends_an_adapted_schema_and_decodes_the_answer() -> None:
    answer = {"ok": True, "score": 7, "details": json.dumps({"why": "fits"})}
    server = _Server(httpx.Response(200, json=_message(_text(json.dumps(answer)))))

    result = await _client(server).generate_structured(
        request=_request(effort="low"), response_model=_Verdict
    )

    assert result == _Verdict(ok=True, score=7, details={"why": "fits"})
    output_config = server.bodies[0]["output_config"]
    assert output_config["effort"] == "low"
    schema = output_config["format"]["schema"]
    assert output_config["format"]["type"] == "json_schema"
    assert schema["additionalProperties"] is False
    # Numeric constraints moved into the description; the free-form dict
    # asked for as a JSON-encoded string.
    assert "minimum" not in schema["properties"]["score"]
    assert "maximum" not in schema["properties"]["score"]
    assert "minimum: 0" in schema["properties"]["score"]["description"]
    assert schema["properties"]["details"]["type"] == "string"


def test_the_decision_and_plan_schemas_keep_their_free_form_fields() -> None:
    """Tool parameters and plan arguments are dicts: they must not come back as {}."""

    for model in (AgentDecision, ExecutionPlanResponseSchema):
        adapted = anthropic_schema(model.model_json_schema())
        text = json.dumps(adapted)
        assert '"additionalProperties": true' not in text
        assert "oneOf" not in text and "minimum" not in text

    decision = {
        "decision_type": "tool_call",
        "reason": "need the act",
        "final_response": None,
        "tool_call": {"tool_name": "retriever", "parameters": '{"query": "Article 21"}'},
        "delegation": None,
        "user_input": None,
        "failure": None,
    }
    decoded = decode_structured(decision, AgentDecision.model_json_schema())
    assert decoded["tool_call"]["parameters"] == {"query": "Article 21"}
    AgentDecision.model_validate(decoded)


def test_a_non_json_encoded_object_is_left_for_validation_to_reject() -> None:
    schema = _Verdict.model_json_schema()
    assert decode_structured({"details": "not json"}, schema) == {"details": "not json"}


async def test_a_structured_answer_cut_off_at_max_tokens_is_truncated(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING)
    server = _Server(
        httpx.Response(200, json=_message(_text('{"ok": tr'), stop_reason="max_tokens"))
    )

    with pytest.raises(ClientOutputTruncatedError):
        await _client(server).generate_structured(request=_request(), response_model=_Verdict)

    assert any(getattr(r, "operation", "") == "llm_output_truncated" for r in caplog.records)


async def test_thinking_that_used_the_whole_cap_is_truncated_not_invalid() -> None:
    server = _Server(
        httpx.Response(
            200,
            json=_message({"type": "thinking", "thinking": ""}, stop_reason="max_tokens"),
        )
    )
    with pytest.raises(ClientOutputTruncatedError):
        await _client(server).generate_structured(request=_request(), response_model=_Verdict)


async def test_a_refusal_is_a_provider_error() -> None:
    server = _Server(
        httpx.Response(
            200,
            json=_message(
                _text(""),
                stop_reason="refusal",
                stop_details={"type": "refusal", "category": "cyber"},
            ),
        )
    )
    with pytest.raises(ClientProviderError) as raised:
        await _client(server).generate(request=_request())
    assert not isinstance(raised.value, ClientInvalidResponseError)


# -- streaming -----------------------------------------------------------------------


def _sse(*events: dict[str, Any]) -> str:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


async def test_stream_yields_text_deltas_and_the_usage_last() -> None:
    body = _sse(
        {"type": "message_start", "message": {"usage": {"input_tokens": 9, "output_tokens": 1}}},
        {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "x"}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Good "}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "day"}},
        {
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn"},
            "usage": {"output_tokens": 4},
        },
        {"type": "message_stop"},
    )
    server = _Server(httpx.Response(200, text=body, headers={"content-type": "text/event-stream"}))

    chunks = [chunk async for chunk in _client(server).stream(request=_request())]

    assert [c.content for c in chunks] == ["Good ", "day", ""]
    final = chunks[-1]
    assert final.is_final and final.finish_reason == "end_turn"
    assert final.usage is not None
    assert (final.usage.prompt_tokens, final.usage.completion_tokens) == (9, 4)
    assert server.bodies[0]["stream"] is True


async def test_a_stream_error_event_is_a_service_error() -> None:
    body = _sse({"type": "error", "error": {"type": "overloaded_error"}})
    server = _Server(httpx.Response(200, text=body))
    with pytest.raises(ClientServiceUnavailableError):
        async for _ in _client(server).stream(request=_request()):
            pass


# -- retries and errors --------------------------------------------------------------


async def test_a_rate_limit_waits_the_retry_after_then_succeeds(no_sleep: AsyncMock) -> None:
    server = _Server(
        httpx.Response(429, headers={"retry-after": "2"}, json={"type": "error"}),
        httpx.Response(200, json=_message()),
    )

    response = await _client(server).generate(request=_request())

    assert response.content == "hello"
    no_sleep.assert_awaited_once_with(2.0)


@pytest.mark.parametrize("status", [500, 503, 529])
async def test_overloaded_and_5xx_are_retried(no_sleep: AsyncMock, status: int) -> None:
    server = _Server(
        httpx.Response(status, json={"type": "error"}), httpx.Response(200, json=_message())
    )
    assert (await _client(server).generate(request=_request())).content == "hello"
    assert len(server.requests) == 2


async def test_x_should_retry_false_is_honoured(no_sleep: AsyncMock) -> None:
    server = _Server(httpx.Response(500, headers={"x-should-retry": "false"}, json={}))
    with pytest.raises(ClientServiceUnavailableError):
        await _client(server).generate(request=_request())
    assert len(server.requests) == 1


async def test_retries_stop_after_the_budget(no_sleep: AsyncMock) -> None:
    server = _Server(*(httpx.Response(529, json={}) for _ in range(3)))
    with pytest.raises(ClientServiceUnavailableError):
        await _client(server).generate(request=_request())
    assert len(server.requests) == 3


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, ClientProviderError),
        (401, ClientAuthenticationError),
        (403, ClientAuthorizationError),
        (404, ClientProviderError),
        (413, ClientRequestTooLargeError),
    ],
)
async def test_client_errors_are_mapped_and_not_retried(
    no_sleep: AsyncMock, status: int, error: type[Exception]
) -> None:
    server = _Server(httpx.Response(status, json={"type": "error"}))
    with pytest.raises(error):
        await _client(server).generate(request=_request())
    assert len(server.requests) == 1
    no_sleep.assert_not_awaited()


async def test_a_429_after_the_budget_is_a_rate_limit(no_sleep: AsyncMock) -> None:
    server = _Server(*(httpx.Response(429, json={}) for _ in range(3)))
    with pytest.raises(ClientRateLimitError):
        await _client(server).generate(request=_request())


async def test_a_connect_failure_is_retried_and_then_mapped(no_sleep: AsyncMock) -> None:
    server = _Server(*(httpx.ConnectError("down") for _ in range(3)))
    with pytest.raises(ClientConnectionError):
        await _client(server).generate(request=_request())
    assert len(server.requests) == 3


async def test_a_read_timeout_is_not_retried(no_sleep: AsyncMock) -> None:
    server = _Server(httpx.ReadTimeout("slow"))
    with pytest.raises(ClientTimeoutError):
        await _client(server).generate(request=_request())
    assert len(server.requests) == 1


async def test_an_error_keeps_none_of_the_providers_body(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    secret = "echoed-prompt-and-sk-ant-part"
    server = _Server(
        httpx.Response(
            401,
            headers={"request-id": "req_123"},
            json={"type": "error", "error": {"message": secret}},
        )
    )
    with pytest.raises(ClientAuthenticationError) as raised:
        await _client(server).generate(request=_request())

    assert raised.value.__cause__ is None and raised.value.__suppress_context__
    assert secret not in caplog.text and KEY not in caplog.text
    (record,) = (r for r in caplog.records if getattr(r, "operation", "") == "anthropic_generate")
    assert (record.status_code, record.provider_request_id) == (401, "req_123")


# -- keys ----------------------------------------------------------------------------


async def test_each_call_reads_the_key_again() -> None:
    store = StaticCredentialStore({LLMProviderEnum.ANTHROPIC: "sk-ant-first"})
    server = _Server(httpx.Response(200, json=_message()), httpx.Response(200, json=_message()))
    client = _client(server, store=store)

    await client.generate(request=_request())
    store.keys[LLMProviderEnum.ANTHROPIC] = "sk-ant-second"
    await client.generate(request=_request())

    assert [r.headers["authorization"] for r in server.requests] == [
        "Bearer sk-ant-first",
        "Bearer sk-ant-second",
    ]


async def test_a_missing_key_raises_before_any_request() -> None:
    server = _Server()
    with pytest.raises(LLMCredentialMissingError):
        await _client(server, store=StaticCredentialStore()).generate(request=_request())
    assert server.requests == []


# -- model list ----------------------------------------------------------------------


async def test_listing_pages_through_the_models_with_their_dates() -> None:
    server = _Server(
        httpx.Response(
            200,
            json={
                "data": [{"id": "claude-sonnet-5-6", "created_at": "2026-12-01T00:00:00Z"}],
                "has_more": True,
                "last_id": "claude-sonnet-5-6",
            },
        ),
        httpx.Response(
            200,
            json={"data": [{"id": "claude-haiku-5-5", "created_at": None}], "has_more": False},
        ),
    )

    listed = await _client(server).list_models()

    assert listed == [
        ListedModel(model="claude-sonnet-5-6", created_at=datetime(2026, 12, 1, tzinfo=UTC)),
        ListedModel(model="claude-haiku-5-5", created_at=None),
    ]
    assert server.requests[1].url.params["after_id"] == "claude-sonnet-5-6"
    assert server.requests[0].headers["authorization"] == f"Bearer {KEY}"


async def test_a_failed_listing_is_mapped() -> None:
    server = _Server(httpx.Response(401, json={}))
    with pytest.raises(ClientAuthenticationError):
        await _client(server).list_models()
