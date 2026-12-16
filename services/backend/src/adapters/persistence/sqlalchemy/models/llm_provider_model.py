"""
llm_provider_models: every model a provider offers, global (one row per
provider and model id), kept in step with the provider's model list by
LLMModelSyncService (application/services/llm_model_sync.py).

A model is pickable for an LLM role only when ``status`` is ready (its check
passed: listed, and one structured call worked) and its provider has a
usable key. A model the provider stopped listing is ``retired``, never
deleted, so a pick of it falls back with a reason instead of vanishing.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from adapters.persistence.sqlalchemy.base import Base
from adapters.persistence.sqlalchemy.mixins import PrimaryKeyMixin
from core.utils.datetime import utcnow


class LLMProviderModel(Base, PrimaryKeyMixin):
    __tablename__ = "llm_provider_models"
    _id_prefix = "lpm"
    __table_args__ = (
        UniqueConstraint("provider", "model"),
        # ck_llm_provider_models_status (naming convention).
        CheckConstraint(
            "status IN ('needs_check', 'ready', 'failed', 'retired')",
            name="status",
        ),
        # "latest": the newest ready model of a provider.
        Index(
            "ix_llm_provider_models_provider_status_created",
            "provider",
            "status",
            "provider_created_at",
        ),
    )

    # An LLMProviderEnum value (LLM_PROVIDERS).
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    # The provider's own model id.
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    # The provider's "created" for the model (groq, xai); NULL for local,
    # whose dates are pull times.
    provider_created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # needs_check | ready | failed | retired (core.llm_models.ModelStatusEnum)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    # Why the last check failed: a code (ModelCheckErrorEnum), never provider text.
    status_detail: Mapped[str | None] = mapped_column(String(32), nullable=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def __repr__(self) -> str:
        return (
            f"LLMProviderModel(id={self.id!r}, provider={self.provider!r}, "
            f"model={self.model!r}, status={self.status!r})"
        )
