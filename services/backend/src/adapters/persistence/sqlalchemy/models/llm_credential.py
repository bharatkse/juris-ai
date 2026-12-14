"""
Provider API keys set from the admin UI, sealed with AES-256-GCM
(adapters/security/credential_crypto.py). One row per provider; a
provider with no row uses its env var (XAI_API_KEY, GROQ_API_KEY).

Kept out of system_settings on purpose: no key, sealed or not, goes
through the settings audit table or its NOTIFY payloads.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from adapters.persistence.sqlalchemy.base import Base
from core.utils.datetime import utcnow


class LLMProviderCredential(Base):
    """
    A provider's sealed key. Keyed by the provider (an LLMProviderEnum
    value, checked by the service, not a database enum, so a new provider
    needs no migration). ``version`` increments on every write; a write
    names the version it read.
    """

    __tablename__ = "llm_provider_credentials"

    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    nonce: Mapped[bytes] = mapped_column(LargeBinary(12), nullable=False)
    # The master key version it was sealed with (LLM_CREDENTIALS_KEY_VERSION).
    key_version: Mapped[int] = mapped_column(Integer, nullable=False)
    # The key's last 4 characters, for the admin UI.
    fingerprint: Mapped[str] = mapped_column(String(4), nullable=False)
    updated_by: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")

    def __repr__(self) -> str:
        return (
            f"LLMProviderCredential(provider={self.provider!r}, "
            f"key_version={self.key_version}, version={self.version})"
        )
