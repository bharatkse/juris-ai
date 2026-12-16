"""
Provider API keys (llm_provider_settings) and their audit log.

One row per provider: the global key, shared by every user. The key is
sealed with AES-256-GCM (adapters/security/credential_crypto.py) under a key
derived from the app secret, with the provider as associated data, so a
row's ciphertext can't be moved to another provider. A provider with no row
falls back to its env var.

Kept out of system_settings: no key, sealed or not, goes through the
settings audit table or its NOTIFY payloads. ``encrypted_api_key`` and
``api_key_nonce`` never appear in a response schema, a ``__repr__`` or a log.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from adapters.persistence.sqlalchemy.base import Base
from adapters.persistence.sqlalchemy.mixins import PrimaryKeyMixin
from core.utils.datetime import utcnow


class LLMProviderSetting(Base):
    """
    A provider's sealed key. ``provider`` is an LLMProviderEnum value checked
    by the service (not a database enum). ``version`` increments on every
    write.
    """

    __tablename__ = "llm_provider_settings"

    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    encrypted_api_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    api_key_nonce: Mapped[bytes] = mapped_column(LargeBinary(12), nullable=False)
    # The key's last 4 characters, for display.
    api_key_fingerprint: Mapped[str] = mapped_column(String(4), nullable=False)
    updated_by: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")

    def __repr__(self) -> str:
        return f"LLMProviderSetting(provider={self.provider!r}, version={self.version})"


class LLMProviderSettingsAuditLog(Base, PrimaryKeyMixin):
    """One row per key set or deleted. No key material."""

    __tablename__ = "llm_provider_settings_audit_log"
    _id_prefix = "lpsa"

    # Who did it. Kept (NULL) if the user is deleted.
    actor_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    # set | delete
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    # The last 4 characters of the key set or deleted.
    api_key_fingerprint: Mapped[str | None] = mapped_column(String(4), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )

    def __repr__(self) -> str:
        return f"LLMProviderSettingsAuditLog(provider={self.provider!r}, action={self.action!r})"
