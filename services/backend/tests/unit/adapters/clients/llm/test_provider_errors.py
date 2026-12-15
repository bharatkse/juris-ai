"""
A hosted provider's error body can echo the request: the prompt, which
holds the user's legal documents. For every status, Groq and xAI keep only
provider, model, status, error type and the provider's request id: in the
log line, in the exception's message, and on the exception
(provider_detail). The SDK/httpx exception is not chained.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from unittest.mock import AsyncMock

import httpx
import pytest
from ollama import ResponseError

from adapters.clients.llm import groq as groq_module
from adapters.clients.llm import xai as xai_module
from adapters.clients.llm.base import LLMClient
from adapters.clients.llm.groq import GroqClient
from adapters.clients.llm.local import LocalLLMClient
from adapters.clients.llm.xai import XAIClient
from core.enums import LLMProviderEnum
from core.exceptions.client import ClientError
from tests.builders.adapters.clients.llm import build_llm_message, build_llm_request
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore

PROMPT = "Clause 7: the tenant Ramesh Iyer shall pay Rs 4,20,000 by 1 March"
REQUEST_ID = "req_7f3a"


def _echo(status: int) -> Callable[[httpx.Request], httpx.Response]:
    def respond(request: httpx.Request) -> httpx.Response:
        sent = json.loads(request.content)["messages"][-1]["content"]
        return httpx.Response(
            status,
            json={"error": {"message": f"Invalid request: {sent}", "type": "invalid_request"}},
            headers={"x-request-id": REQUEST_ID},
        )

    return respond


def _groq(handler: Callable[[httpx.Request], httpx.Response]) -> LLMClient:
    client = GroqClient(
        credentials=StaticCredentialStore({LLMProviderEnum.GROQ: "gsk_k"}), model="m"
    )
    client._client._client._transport = httpx.MockTransport(handler)
    return client


def _xai(handler: Callable[[httpx.Request], httpx.Response]) -> LLMClient:
    base_url = "https://api.x.ai/v1"
    client = XAIClient(
        credentials=StaticCredentialStore({LLMProviderEnum.XAI: "xai-k"}),
        model="grok-4.7",
        base_url=base_url,
        timeout_s=10,
    )
    client._http = httpx.AsyncClient(base_url=base_url, transport=httpx.MockTransport(handler))
    return client


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(groq_module.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(xai_module.asyncio, "sleep", AsyncMock())


@pytest.mark.parametrize("build", [_groq, _xai], ids=["groq", "xai"])
@pytest.mark.parametrize("status", [400, 401, 403, 404, 413, 422, 429, 500, 503])
async def test_a_failed_call_keeps_none_of_the_providers_body(
    build: Callable[..., LLMClient],
    status: int,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = build(_echo(status))
    request = build_llm_request(messages=(build_llm_message(content=PROMPT),))

    with caplog.at_level(logging.DEBUG), pytest.raises(ClientError) as caught:
        await client.generate(request=request)

    error = caught.value
    assert PROMPT not in str(error)
    assert PROMPT not in error.message
    assert error.__cause__ is None
    assert error.__suppress_context__ is True
    detail = error.provider_detail
    assert detail is not None
    assert (detail.provider, detail.model, detail.status_code, detail.request_id) == (
        client.provider,
        client.model,
        status,
        REQUEST_ID,
    )

    failures = [r for r in caplog.records if r.getMessage() == "LLM provider call failed."]
    assert len(failures) == 1
    assert failures[0].provider_request_id == REQUEST_ID
    assert failures[0].status_code == status
    # The Groq SDK's own DEBUG request log is the request, not an error, and
    # setup_logging() pins the "groq" logger at WARNING (test_logger.py).
    for record in [r for r in caplog.records if not r.name.startswith("groq")]:
        assert PROMPT not in record.getMessage()
        assert PROMPT not in json.dumps(record.__dict__, default=str)


@pytest.mark.parametrize("build", [_groq, _xai], ids=["groq", "xai"])
async def test_a_stream_that_fails_keeps_none_of_the_providers_body(
    build: Callable[..., LLMClient],
) -> None:
    client = build(_echo(400))
    request = build_llm_request(messages=(build_llm_message(content=PROMPT),))

    with pytest.raises(ClientError) as caught:
        async for _ in client.stream(request=request):
            pass

    assert PROMPT not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.provider_detail is not None
    assert caught.value.provider_detail.status_code == 400


def _ollama_error(status: int) -> Exception:
    return ResponseError(f"model failed on: {PROMPT}", status_code=status)


@pytest.mark.parametrize(
    "error",
    [_ollama_error(400), _ollama_error(500), ConnectionError(PROMPT), TimeoutError(PROMPT)],
    ids=["400", "500", "connection", "timeout"],
)
async def test_an_ollama_failure_keeps_none_of_its_message(
    error: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    """Ollama is local, but its errors land in log retention all the same."""

    client = LocalLLMClient(base_url="http://ollama:11434", model="qwen3:8b")
    client._client.chat = AsyncMock(side_effect=error)
    request = build_llm_request(messages=(build_llm_message(content=PROMPT),))

    with caplog.at_level(logging.DEBUG), pytest.raises(ClientError) as caught:
        await client.generate(request=request)

    assert PROMPT not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True
    detail = caught.value.provider_detail
    assert detail is not None
    assert (detail.provider, detail.model) == (LLMProviderEnum.LOCAL.value, "qwen3:8b")
    for record in caplog.records:
        assert PROMPT not in record.getMessage()
        assert PROMPT not in json.dumps(record.__dict__, default=str)
