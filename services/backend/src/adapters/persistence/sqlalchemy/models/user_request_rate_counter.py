"""
user_request_rate_counters: requests per user per minute, for the
request-rate limit (RATE_LIMIT_REQUESTS_PER_MINUTE, 429
RATE_LIMIT_EXCEEDED). One row per (user, minute), added to atomically by
RequestRateLimiter. Not token usage: that is llm_call_token_usage and
user_token_quota_usage.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column

from adapters.persistence.sqlalchemy.base import Base


class UserRequestRateCounter(Base):
    __tablename__ = "user_request_rate_counters"

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # The minute the count is for (UTC, seconds zeroed).
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    request_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
