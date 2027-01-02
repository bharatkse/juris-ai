"""
cleanup_confirmations: the automatic cleanups that may delete on this database.
Without its row a cleanup deletes nothing (application/services/
agent_state_cleanup.py, conversation_purge.py).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from adapters.persistence.sqlalchemy.base import Base
from core.utils.datetime import utcnow


class CleanupConfirmation(Base):
    __tablename__ = "cleanup_confirmations"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    confirmed_by: Mapped[str] = mapped_column(String(128), nullable=False)
    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    # The CONVERSATION_PURGE_DAYS that was confirmed; only the purge has one.
    period_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
