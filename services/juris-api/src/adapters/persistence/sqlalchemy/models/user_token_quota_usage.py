"""
user_token_quota_usage: a user's quota counter per window (core/quota.py).
One row per (user, daily|weekly, local start date of the window), added to
atomically (INSERT ... ON CONFLICT DO UPDATE) by TokenUsageRecorder for
each counted call: remote providers only, signed-in users only.

Read at turn start by TokenQuotaService. Rows older than 8 weeks are
pruned (make token-usage-prune).
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from adapters.persistence.sqlalchemy.base import Base


class UserTokenQuotaUsage(Base):
    __tablename__ = "user_token_quota_usage"

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # daily | weekly
    quota_window: Mapped[str] = mapped_column(String(8), primary_key=True)
    # The window's first local day (USAGE_QUOTA_TIMEZONE); a Monday for weekly.
    window_start: Mapped[date] = mapped_column(Date, primary_key=True)
    tokens_used: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
