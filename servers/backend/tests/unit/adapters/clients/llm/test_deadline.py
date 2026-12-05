"""
The provider call is cancelled when the turn deadline is already up.

Groq's SDK sleeps inside a 429 retry. deadline_within() only publishes
the clock; LLMClient.generate() has to stop the call.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest

from adapters.clients.llm.base import LLMClient
from core.deadline import deadline_within
from core.dto.clients.llm import LLMRequestDTO, LLMResponseDTO, LLMStreamChunkDTO
from core.exceptions.client import ClientTimeoutError
from tests.builders.adapters.clients.llm import build_llm_request

pytestmark = pytest.mark.asyncio


class _SleepingClient(LLMClient):
    def __init__(self) -> None:
        self.cancelled = False

    @property
    def provider(self) -> str:
        return "stub"

    @property
    def model(self) -> str:
        return "stub"

    async def _generate(self, *, request: LLMRequestDTO) -> LLMResponseDTO:
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        raise AssertionError("the sleep should have been cancelled")

    async def stream(self, *, request: LLMRequestDTO) -> AsyncIterator[LLMStreamChunkDTO]:
        raise NotImplementedError


async def test_generate_is_cancelled_when_the_deadline_is_already_spent() -> None:
    client = _SleepingClient()

    with deadline_within(0.05), pytest.raises(ClientTimeoutError):
        await client.generate(request=build_llm_request())

    assert client.cancelled is True
