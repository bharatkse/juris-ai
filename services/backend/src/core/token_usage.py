"""
Per-call LLM token usage: who used which model, how many tokens.

LLMClient.generate() and stream() report one LLMCallTokenUsageDTO per
call, ok or failed, to the installed recorder (main.py installs
TokenUsageRecorder, which writes llm_call_token_usage and the quota
counters in user_token_quota_usage). User, conversation and request come
from the request context (ContextVar), never from a client's constructor:
clients are process-lifetime singletons shared by every request.

Counts and identifiers only, never prompt or answer text. Cost is not
tracked.

With no recorder installed (tests, scripts) nothing is built or kept:
callers check token_usage_recording() first, and
emit_call_token_usage() is a silent no-op. The recorder is called
synchronously from the call's own task and must neither block nor raise.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

LLMCallStatus = Literal["ok", "error"]
# routing | query: an LLM role's call (core/llm_roles.py); internal: judges,
# guardrails, summarization and other calls outside the roles.
LLMCallRole = Literal["routing", "query", "internal"]
LLM_CALL_ROLES: tuple[LLMCallRole, ...] = ("routing", "query", "internal")


@dataclass(frozen=True, slots=True)
class LLMCallTokenUsageDTO:
    user_id: str | None
    conversation_id: str | None
    # The chat turn: the HTTP request id (X-Request-ID); a resumed
    # approval turn keeps its original one.
    request_id: str | None
    role: LLMCallRole
    provider: str
    model: str
    status: LLMCallStatus
    latency_ms: int
    created_at: datetime
    # Whose key the call used: user | global | env (core/credentials.py);
    # None for a call that needs no key (local) or failed before reading one.
    key_source: str | None = None
    # None when the provider returned no usage (a failed call).
    input_tokens: int | None = None
    output_tokens: int | None = None
    # A reasoning model's reasoning tokens, when the provider reports them
    # (completion_tokens_details.reasoning_tokens); None when absent.
    reasoning_tokens: int | None = None
    total_tokens: int | None = None


TokenUsageSink = Callable[[LLMCallTokenUsageDTO], None]

_sink: TokenUsageSink | None = None


def install_token_usage_sink(sink: TokenUsageSink | None) -> None:
    """Where call usage goes (None: nowhere). Set at startup, cleared at shutdown."""

    global _sink
    _sink = sink


def token_usage_recording() -> bool:
    """Whether a recorder is installed; without one, don't build the DTO."""

    return _sink is not None


def emit_call_token_usage(usage: LLMCallTokenUsageDTO) -> None:
    """Hand one call's usage to the recorder; a silent no-op without one."""

    if _sink is not None:
        _sink(usage)
