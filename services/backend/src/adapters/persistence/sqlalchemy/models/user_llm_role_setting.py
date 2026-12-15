"""
user_llm_role_settings: a user's own choice for an LLM role (core/llm_roles.py).

Used for their turns only while llm.user_overrides_enabled is on, and only
when the model is still allowed and a key for its provider is available to
them (core.llm_roles.resolve_user_role); otherwise the global role applies.
Never deleted by a flag change: switching the flag back on restores them.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from adapters.persistence.sqlalchemy.base import Base
from core.utils.datetime import utcnow


class UserLLMRoleSetting(Base):
    __tablename__ = "user_llm_role_settings"

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # routing | query
    role: Mapped[str] = mapped_column(String(16), primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    temperature: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # low | medium | high
    reasoning_effort: Mapped[str | None] = mapped_column(String(8), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:
        return (
            f"UserLLMRoleSetting(user_id={self.user_id!r}, role={self.role!r}, "
            f"provider={self.provider!r}, model={self.model!r})"
        )
