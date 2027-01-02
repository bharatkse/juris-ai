"""
retention_records: what was removed or rewritten for good, and when. IDs,
dates and counts, never content.

Rows are only ever added: the migration takes UPDATE and DELETE from the app's
role, and a trigger refuses them for every role. Each row's MAC covers the row
and the one before it (application/services/retention_log.py).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, DateTime, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from adapters.persistence.sqlalchemy.base import Base


class RetentionRecord(Base):
    __tablename__ = "retention_records"

    # Counts up by one: a gap is a missing row.
    sequence: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    # RetentionRecordKindEnum
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    # The purged conversation: whose it was, and when they deleted it.
    conversation_id: Mapped[str | None] = mapped_column(String(64), index=True)
    user_id: Mapped[str | None] = mapped_column(String(64), index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # An operator's command: who ran it.
    actor: Mapped[str | None] = mapped_column(String(128))

    # Rows removed per table, or rewritten per event type.
    counts: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)

    chain_key_id: Mapped[str] = mapped_column(String(32), nullable=False)
    previous_mac: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    mac: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
