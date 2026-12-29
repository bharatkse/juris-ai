"""
Unit tests for RequestContext.
"""

from __future__ import annotations

import asyncio

from core.models.response import AIUsageModel
from core.request_context import RequestContext, acting_agent, current_acting_agent


def test_request_context_generates_request_id() -> None:
    """
    It should generate a request identifier by default.
    """

    context = RequestContext()

    assert context.request_id
    assert isinstance(
        context.request_id,
        str,
    )


def test_request_context_uses_provided_values() -> None:
    """
    It should store the provided context values.
    """

    ai = AIUsageModel(
        provider="groq",
        model="llama-3",
    )

    context = RequestContext(
        request_id="request_123",
        conversation_id="conversation_123",
        trace_id="trace_123",
        ai=ai,
    )

    assert context.request_id == "request_123"
    assert context.conversation_id == "conversation_123"
    assert context.trace_id == "trace_123"
    assert context.ai is ai


def test_to_metadata_returns_metadata() -> None:
    """
    It should convert the request context into metadata.
    """

    ai = AIUsageModel(
        provider="groq",
        model="llama-3",
    )

    context = RequestContext(
        request_id="request_123",
        conversation_id="conversation_123",
        trace_id="trace_123",
        ai=ai,
    )

    metadata = context.to_metadata()

    assert metadata.request_id == "request_123"
    assert metadata.trace_id == "trace_123"
    assert metadata.ai is ai


def test_to_metadata_uses_defaults() -> None:
    """
    It should create metadata when optional values are absent.
    """

    context = RequestContext()

    metadata = context.to_metadata()

    assert metadata.request_id == context.request_id
    assert metadata.trace_id is None
    assert metadata.ai is None
    assert metadata.timestamp is not None


async def test_parallel_agents_each_keep_their_own_name() -> None:
    """Two steps of one plan run at once, and each may call a tool."""

    both_running = asyncio.Barrier(2)

    async def call(agent: str) -> str | None:
        with acting_agent(agent):
            await both_running.wait()
            await asyncio.sleep(0)
            return current_acting_agent()

    assert await asyncio.gather(call("legal"), call("contract")) == ["legal", "contract"]
    assert current_acting_agent() is None
