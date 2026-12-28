"""
Provider API key persistence: llm_provider_settings (one sealed shared key
per provider) and llm_provider_settings_audit_log.

Read by EncryptedCredentialStore (adapters/credentials/encrypted_store.py),
which keeps sealed rows, never plaintext, in memory; written by
LLMCredentialService, which owns the transaction: the row, its audit row,
the models' status change and the change notification commit together.
Never commits.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.dialects import postgresql, sqlite

from adapters.persistence.sqlalchemy.models.llm_provider_setting import (
    LLMProviderSetting,
    LLMProviderSettingsAuditLog,
)
from adapters.persistence.sqlalchemy.repositories.base import BaseRepository
from adapters.security.credential_crypto import SealedCredential
from core.utils.datetime import utcnow

# Postgres channel a key write notifies, so every API worker drops its
# cached rows (wiring/runtime_settings.py listens). Payload: the provider.
LLM_CREDENTIALS_CHANNEL = "llm_credentials_changed"


class LLMProviderSettingRepository(BaseRepository[LLMProviderSetting]):
    _model = LLMProviderSetting

    async def list_all(self) -> list[LLMProviderSetting]:
        result = await self._session.execute(select(LLMProviderSetting))
        return list(result.scalars().all())

    async def put(
        self, *, provider: str, sealed: SealedCredential, fingerprint: str, updated_by: str | None
    ) -> None:
        """Store the provider's key, replacing the one stored (version + 1)."""

        values: dict[str, Any] = {
            "encrypted_api_key": sealed.ciphertext,
            "api_key_nonce": sealed.nonce,
            "api_key_fingerprint": fingerprint,
            "updated_by": updated_by,
            "updated_at": utcnow(),
        }
        dialect = postgresql if self._session.bind.dialect.name == "postgresql" else sqlite
        statement = dialect.insert(LLMProviderSetting).values(
            provider=provider, version=1, **values
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[LLMProviderSetting.provider],
                set_={**values, "version": LLMProviderSetting.version + 1},
            )
        )

    async def remove(self, *, provider: str) -> str | None:
        """Delete the provider's key; its fingerprint, or None when there was none."""

        result = await self._session.execute(
            delete(LLMProviderSetting)
            .where(LLMProviderSetting.provider == provider)
            .returning(LLMProviderSetting.api_key_fingerprint)
        )
        return result.scalar_one_or_none()

    async def notify_changed(self, *, provider: str) -> None:
        """
        Tell every worker the key changed (delivered on commit, not at all
        on rollback). A no-op elsewhere (SQLite in unit tests).
        """

        if self._session.bind.dialect.name != "postgresql":
            return
        await self._session.execute(
            text("SELECT pg_notify(:channel, :payload)"),
            {"channel": LLM_CREDENTIALS_CHANNEL, "payload": provider},
        )


class LLMProviderSettingsAuditLogRepository(BaseRepository[LLMProviderSettingsAuditLog]):
    _model = LLMProviderSettingsAuditLog

    async def add(
        self,
        *,
        actor_user_id: str | None,
        provider: str,
        action: str,
        api_key_fingerprint: str | None,
        request_id: str | None,
    ) -> None:
        self._session.add(
            LLMProviderSettingsAuditLog(
                actor_user_id=actor_user_id,
                provider=provider,
                action=action,
                api_key_fingerprint=api_key_fingerprint,
                request_id=request_id,
            )
        )
        await self.flush()
