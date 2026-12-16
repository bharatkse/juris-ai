"""
InternalLLMClient: internal calls (judges, summarization, memory extraction,
the prompt-attack classifier's stand-in) go to Groq when it has a usable key,
else to the local model; a Groq call that can't be answered is repeated once
on the local model, and the local model's own failure is raised.
"""

from __future__ import annotations

import pytest
from pydantic import BaseModel

from adapters.clients.llm.internal import LOCAL_FALLBACK_ERRORS, InternalLLMClient
from core.credentials import ProviderKeyStatus
from core.enums import LLMProviderEnum
from core.exceptions.client import (
    ClientConnectionError,
    ClientError,
    ClientInvalidResponseError,
    ClientProviderError,
    ClientServiceUnavailableError,
)
from core.exceptions.credentials import LLMCredentialMissingError
from core.llm_models import KeyStatusEnum
from tests.unit.adapters.clients.llm.test_failover import REQUEST, FakeClient

pytestmark = pytest.mark.asyncio


class _Keys:
    def __init__(self, status: KeyStatusEnum) -> None:
        self.status = status
        self.asked: list[LLMProviderEnum] = []

    async def key_status(self, provider: LLMProviderEnum) -> ProviderKeyStatus:
        self.asked.append(provider)
        return ProviderKeyStatus(provider=provider, key_status=self.status)


def _client(
    *,
    key: KeyStatusEnum = KeyStatusEnum.READY,
    groq_error: ClientError | None = None,
    local_error: ClientError | None = None,
    local_content: str = "local answer",
) -> tuple[InternalLLMClient, FakeClient, FakeClient]:
    groq = FakeClient(provider="groq", error=groq_error, content="groq answer")
    local = FakeClient(provider="local", error=local_error, content=local_content)
    return InternalLLMClient(groq=groq, local=local, keys=_Keys(key)), groq, local  # type: ignore[arg-type]


async def test_a_usable_groq_key_sends_the_call_to_groq_as_asked() -> None:
    client, groq, local = _client()

    response = await client.generate(request=REQUEST)

    assert (response.provider, response.content) == ("groq", "groq answer")
    assert groq.requests == [REQUEST]
    assert local.requests == []


@pytest.mark.parametrize("key", [KeyStatusEnum.NONE, KeyStatusEnum.INVALID])
async def test_no_usable_groq_key_sends_the_call_to_the_local_model(key: KeyStatusEnum) -> None:
    client, groq, local = _client(key=key)

    response = await client.generate(request=REQUEST)

    assert response.provider == "local"
    assert groq.requests == []
    (sent,) = local.requests
    # A Groq model name means nothing to Ollama: the override is dropped.
    assert sent.inference.model is None
    assert sent.messages == REQUEST.messages
    assert sent.inference.temperature == REQUEST.inference.temperature


@pytest.mark.parametrize("error_type", LOCAL_FALLBACK_ERRORS)
async def test_groq_failing_repeats_the_call_on_the_local_model(error_type) -> None:
    error = error_type(provider="groq") if error_type is LLMCredentialMissingError else error_type()
    client, groq, local = _client(groq_error=error)

    response = await client.generate(request=REQUEST)

    assert response.provider == "local"
    assert len(groq.requests) == 1
    assert local.requests[0].inference.model is None


@pytest.mark.parametrize(
    "error", [ClientProviderError(message="400"), ClientInvalidResponseError()]
)
async def test_other_groq_errors_are_raised_without_a_local_call(error: ClientError) -> None:
    client, _groq, local = _client(groq_error=error)

    with pytest.raises(type(error)):
        await client.generate(request=REQUEST)

    assert local.requests == []


async def test_the_local_models_failure_is_raised() -> None:
    client, _groq, _local = _client(
        groq_error=ClientServiceUnavailableError(), local_error=ClientConnectionError()
    )

    with pytest.raises(ClientConnectionError):
        await client.generate(request=REQUEST)


async def test_route_and_model_on_name_the_model_that_answers() -> None:
    client, groq, local = _client()
    assert await client.route() is groq
    assert client.model_on(groq, "judge-model") == "judge-model"
    assert client.model_on(groq, None) == groq.model
    # The local model ignores the requested override.
    assert client.model_on(local, "judge-model") == local.model

    no_key, _groq, no_key_local = _client(key=KeyStatusEnum.NONE)
    assert await no_key.route() is no_key_local


class _Verdict(BaseModel):
    verdict: str


async def test_a_structured_call_takes_the_same_route() -> None:
    client, groq, local = _client(key=KeyStatusEnum.NONE, local_content='{"verdict": "benign"}')

    result = await client.generate_structured(request=REQUEST, response_model=_Verdict)

    assert result.verdict == "benign"
    assert groq.requests == []
    assert local.requests[0].response_format is not None


async def test_stream_yields_the_whole_response_once() -> None:
    client, _groq, _local = _client()

    chunks = [chunk async for chunk in client.stream(request=REQUEST)]

    assert [(chunk.content, chunk.is_final) for chunk in chunks] == [("groq answer", True)]
