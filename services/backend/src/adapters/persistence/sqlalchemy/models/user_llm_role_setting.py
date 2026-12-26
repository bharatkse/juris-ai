"""
user_llm_role_settings: a user's own pick for an LLM role
(core/llm_roles.py), one of the global models (llm_provider_models).

No row, or ``model_id`` NULL (or the model deleted: ON DELETE SET NULL),
means the global default for the role. A pick that can't be used this turn
(retired, not ready, its provider's key missing or unreadable) falls back
to the global default (application/services/user_llm_settings.py
UserRoleResolver); the row is kept, so it applies again once usable.
Cached per user in Redis (UserRolePicks), never the resolved config.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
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
    model_id: Mapped[str | None] = mapped_column(
        ForeignKey("llm_provider_models.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # The reasoning effort picked with the model (one it takes,
    # config/llm_providers.yaml); NULL: Auto, the model's default.
    reasoning_effort: Mapped[str | None] = mapped_column(String(16), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:
        return (
            f"UserLLMRoleSetting(user_id={self.user_id!r}, role={self.role!r}, "
            f"model_id={self.model_id!r})"
        )
