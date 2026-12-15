"""
Provider API keys (llm_provider_settings) and their audit log.

One row per (owner, provider): the global key (owner_user_id NULL, set by
an admin) or a user's own key (bring your own key). The key is sealed with
AES-256-GCM (adapters/security/credential_crypto.py) under a versioned
master key, with "<owner or global>:<provider>" as associated data, so a
row's ciphertext can't be moved to another user, to global, or to another
provider. A provider with no row falls back: user -> global -> env var.

Kept out of system_settings: no key, sealed or not, goes through the
settings audit table or its NOTIFY payloads. ``encrypted_api_key`` and
``api_key_nonce`` never appear in a response schema, a ``__repr__`` or a log.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from adapters.persistence.sqlalchemy.base import Base
from adapters.persistence.sqlalchemy.mixins import PrimaryKeyMixin
from core.utils.datetime import utcnow


class LLMProviderSetting(Base, PrimaryKeyMixin):
    """
    A provider's sealed key, global or one user's. ``provider`` is an
    LLMProviderEnum value checked by the service (not a database enum: a new
    provider needs no migration). ``version`` increments on every write; a
    write names the version it read.
    """

    __tablename__ = "llm_provider_settings"
    _id_prefix = "lps"
    __table_args__ = (
        UniqueConstraint("owner_user_id", "provider"),
        # One global key per provider (NULLs are distinct in the constraint above).
        Index(
            "uq_llm_provider_settings_global_provider",
            "provider",
            unique=True,
            postgresql_where=text("owner_user_id IS NULL"),
            sqlite_where=text("owner_user_id IS NULL"),
        ),
    )

    # NULL: the global key. A user's own key goes with the user.
    owner_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    encrypted_api_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    api_key_nonce: Mapped[bytes] = mapped_column(LargeBinary(12), nullable=False)
    # The master key version it was sealed with (LLM_CREDENTIALS_KEY_VERSION).
    api_key_version: Mapped[int] = mapped_column(Integer, nullable=False)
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
        return (
            f"LLMProviderSetting(owner={self.owner_user_id or 'global'}, "
            f"provider={self.provider!r}, api_key_version={self.api_key_version}, "
            f"version={self.version})"
        )


class LLMProviderSettingsAuditLog(Base, PrimaryKeyMixin):
    """One row per key set, deleted or resealed, global or a user's. No key material."""

    __tablename__ = "llm_provider_settings_audit_log"
    _id_prefix = "lpsa"

    # Whose key: NULL for the global key. Kept if the user is deleted.
    owner_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # Who did it: the user themselves, or an admin (global keys, revocations).
    actor_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    # set | delete | rotate (resealed under a new master key; no actor)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    # The last 4 characters of the key set or deleted.
    api_key_fingerprint: Mapped[str | None] = mapped_column(String(4), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )

    def __repr__(self) -> str:
        return (
            f"LLMProviderSettingsAuditLog(owner={self.owner_user_id or 'global'}, "
            f"provider={self.provider!r}, action={self.action!r})"
        )
