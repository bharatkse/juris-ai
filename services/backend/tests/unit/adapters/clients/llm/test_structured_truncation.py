"""
A structured reply cut off at max_tokens (finish_reason "length") is
ClientOutputTruncatedError, logged as such, and not retried by the agent
runtime: the same request under the same cap is cut off again. Seen on
grok-4.7 (2026-12-16): completion_tokens 2048 = the cap, a FINAL of ~9.3k
characters ending mid-string.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator

import pytest
from pydantic import BaseModel

from adapters.clients.llm.base import LLMClient
from core.dto.clients.llm import (
    LLMRequestDTO,
    LLMResponseDTO,
    LLMStreamChunkDTO,
    LLMTokenUsageDTO,
)
from core.exceptions.client import ClientInvalidResponseError, ClientOutputTruncatedError
from tests.builders.adapters.clients.llm import build_llm_request
from wiring.factories.executor import build_retry_classifier


class _Decision(BaseModel):
    decision_type: str
    answer: str


class _Answering(LLMClient):
    def __init__(self, content: str, finish_reason: str) -> None:
        self._content = content
        self._finish_reason = finish_reason

    @property
    def provider(self) -> str:
        return "xai"

    @property
    def model(self) -> str:
        return "grok-4.7"

    async def _generate(self, *, request: LLMRequestDTO) -> LLMResponseDTO:
        return LLMResponseDTO(
            content=self._content,
            provider="xai",
            model="grok-4.7",
            finish_reason=self._finish_reason,
            usage=LLMTokenUsageDTO(
                prompt_tokens=4056,
                completion_tokens=2048,
                total_tokens=6104,
                reasoning_tokens=190,
            ),
        )

    async def stream(self, *, request: LLMRequestDTO) -> AsyncIterator[LLMStreamChunkDTO]:
        raise NotImplementedError
        yield  # pragma: no cover


_CUT_OFF = '{"decision_type":"final","answer":"force majeure covers events beyond control (natural disaster,'


async def test_a_reply_cut_off_at_the_cap_is_a_truncation(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="adapters.clients.llm.base")
    client = _Answering(_CUT_OFF, finish_reason="length")

    with pytest.raises(ClientOutputTruncatedError) as raised:
        await client.generate_structured(request=build_llm_request(), response_model=_Decision)

    assert not isinstance(raised.value, ClientInvalidResponseError)
    (record,) = (
        r for r in caplog.records if getattr(r, "operation", None) == "llm_output_truncated"
    )
    assert (record.completion_tokens, record.reasoning_tokens) == (2048, 190)


async def test_bad_json_that_was_not_cut_off_stays_an_invalid_response() -> None:
    client = _Answering('{"decision_type": 3}', finish_reason="stop")

    with pytest.raises(ClientInvalidResponseError):
        await client.generate_structured(request=build_llm_request(), response_model=_Decision)


def test_a_truncation_is_not_retried_but_an_invalid_response_is() -> None:
    classifier = build_retry_classifier()

    assert not classifier.is_retryable(error=ClientOutputTruncatedError())
    assert classifier.is_retryable(error=ClientInvalidResponseError())
