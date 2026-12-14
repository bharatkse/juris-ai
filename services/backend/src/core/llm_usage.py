"""
Per-call LLM usage events: who used which model, how many tokens.

LLMClient.generate() and stream() build one LLMUsageEvent per call, ok or
failed, and hand it to the installed sink (main.py installs a buffered
database writer, adapters/persistence/.../llm_usage_writer.py). The user,
conversation and request come from the request context (ContextVar), never
from a client's constructor: clients are process-lifetime singletons
shared by every request.

An event carries counts and identifiers only, never prompt or answer
text. No price is known for any model, so cost is always None (unknown),
never 0.

The sink is called synchronously from the call's own task and must not
block or raise: install_llm_usage_sink() wraps nothing, so a sink that can
fail must catch its own errors.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

LLMUsageStatus = Literal["ok", "error"]


@dataclass(frozen=True, slots=True)
class LLMUsageEvent:
    user_id: str | None
    conversation_id: str | None
    # The chat turn: the HTTP request id (X-Request-ID).
    request_id: str | None
    # routing | query for a role's call; None for judges, summarization
    # and other non-role calls.
    role: str | None
    provider: str
    model: str
    status: LLMUsageStatus
    latency_ms: int
    created_at: datetime
    # None when the provider returned no usage (a failed call).
    input_tokens: int | None = None
    output_tokens: int | None = None
    # A reasoning model's reasoning tokens, when the provider reports them
    # (completion_tokens_details.reasoning_tokens); None when absent.
    reasoning_tokens: int | None = None
    total_tokens: int | None = None
    # Always None: no model is priced. Never 0.
    cost_usd: float | None = None


LLMUsageSink = Callable[[LLMUsageEvent], None]

_sink: LLMUsageSink | None = None


def install_llm_usage_sink(sink: LLMUsageSink | None) -> None:
    """Where events go (None: dropped). Set once at startup, cleared at shutdown."""

    global _sink
    _sink = sink


def emit_llm_usage(event: LLMUsageEvent) -> None:
    """Hand one call's event to the sink; a no-op when none is installed."""

    if _sink is not None:
        _sink(event)
