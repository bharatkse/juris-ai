"""
user_token_quota_resets: the audit of manual quota resets
(POST /admin/usage/users/{user_id}/reset). One row per window reset: whose
counter, which window, how many tokens it held, who reset it and when.

Written in the same transaction as the reset itself
(TokenQuotaResetService). A reset zeroes the window's counter in
user_token_quota_usage only; llm_call_token_usage, the per-call history,
is never touched.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from adapters.persistence.sqlalchemy.base import Base
from adapters.persistence.sqlalchemy.mixins import PrimaryKeyMixin
from core.utils.datetime import utcnow


class UserTokenQuotaReset(Base, PrimaryKeyMixin):
    __tablename__ = "user_token_quota_resets"
    _id_prefix = "uqrs"

    # SET NULL, not CASCADE: the audit outlives the users it names.
    user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # daily | weekly
    quota_window: Mapped[str] = mapped_column(String(8), nullable=False)
    window_start: Mapped[date] = mapped_column(Date, nullable=False)
    tokens_cleared: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reset_by: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reset_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
