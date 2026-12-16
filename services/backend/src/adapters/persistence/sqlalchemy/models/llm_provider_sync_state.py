"""
llm_provider_sync_state: the last model-list sync per provider (one row per
provider, written by LLMModelSyncService). A failed sync leaves the models
as they were and records a code here, shown in Settings → Models.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from adapters.persistence.sqlalchemy.base import Base


class LLMProviderSyncState(Base):
    __tablename__ = "llm_provider_sync_state"

    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    # When a sync last finished, whether or not it succeeded.
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # NULL after a successful sync; else a ModelCheckErrorEnum code, never
    # the provider's text.
    last_sync_error: Mapped[str | None] = mapped_column(String(32), nullable=True)

    def __repr__(self) -> str:
        return (
            f"LLMProviderSyncState(provider={self.provider!r}, "
            f"last_sync_error={self.last_sync_error!r})"
        )
