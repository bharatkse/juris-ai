"""
send_slots: the approved sends that count towards the send limits. IDs and
times, never a recipient or text.

No foreign keys: deleting or purging a chat must not free its slots.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from adapters.persistence.sqlalchemy.base import Base


class SendSlot(Base):
    __tablename__ = "send_slots"

    # One action is one message, however often its send is tried.
    agent_action_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    # By the database's clock, the same for every worker.
    taken_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        Index("ix_send_slots_taken_at", "taken_at"),
        Index("ix_send_slots_user_id_taken_at", "user_id", "taken_at"),
    )
