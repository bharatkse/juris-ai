"""
agent_runs: which conversation each saved agent run belongs to. One row per
LangGraph thread, committed before the run writes any state.

The checkpoint tables are keyed by thread_id alone, so this is what lets a
deleted conversation's saved state be found and removed. No foreign keys: the
row has to outlive the conversation and the user until the state is gone.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from adapters.persistence.sqlalchemy.base import Base
from core.utils.datetime import utcnow


class AgentRun(Base):
    __tablename__ = "agent_runs"

    thread_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    # The run may still write state until then, whatever happened to its worker.
    active_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Set by the run itself when it ends or pauses for an approval.
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The last time cleanup deleted its state. The row goes when a later pass,
    # after active_until, finds nothing more.
    state_deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
