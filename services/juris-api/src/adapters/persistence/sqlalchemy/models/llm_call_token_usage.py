"""
llm_call_token_usage: one row per LLM call, ok or failed. Who used which
provider and model, for which turn, and how many tokens
(core/token_usage.py). Written by TokenUsageRecorder; a query's usage is
the SUM over its request_id.

Counts and identifiers only, never prompt or answer text. Kept
TOKEN_USAGE_RETENTION_DAYS (make token-usage-prune).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from adapters.persistence.sqlalchemy.base import Base
from adapters.persistence.sqlalchemy.mixins import PrimaryKeyMixin


class LLMCallTokenUsage(Base, PrimaryKeyMixin):
    __tablename__ = "llm_call_token_usage"
    _id_prefix = "lctu"
    __table_args__ = (
        Index("ix_llm_call_token_usage_user_id_created_at", "user_id", "created_at"),
        Index("ix_llm_call_token_usage_request_id", "request_id"),
        # The retention prune deletes by age.
        Index("ix_llm_call_token_usage_created_at", "created_at"),
    )

    # None for calls made outside a signed-in request (startup, background jobs).
    user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    # No foreign key: a deleted conversation keeps its usage history.
    conversation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # The chat turn (X-Request-ID); a resumed approval turn keeps the original turn's.
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # routing | query | internal (judges, guardrails, summarization).
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    # Whose API key: user (the user's own, not counted toward the quota) |
    # global | env; None when no key was read (local, or failed before).
    key_source: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # None when the provider returned no usage (a failed call).
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # None when the provider doesn't report reasoning tokens.
    reasoning_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # ok | error
    status: Mapped[str] = mapped_column(String(8), nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
