"""
Provider API key persistence: llm_provider_settings (sealed keys, global or
per user) and llm_provider_settings_audit_log.

Read by EncryptedCredentialStore (adapters/credentials/encrypted_store.py),
which keeps sealed rows, never plaintext, in memory; written by
LLMCredentialService, which owns the transaction: the row, its audit row
and the change notification commit together. Never commits.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ColumnElement, delete, func, insert, select, text, update
from sqlalchemy.exc import IntegrityError

from adapters.persistence.sqlalchemy.models.llm_provider_setting import (
    LLMProviderSetting,
    LLMProviderSettingsAuditLog,
)
from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.repositories.base import BaseRepository
from adapters.security.credential_crypto import SealedCredential

# Postgres channel a key write notifies, so every API worker drops that
# row from its cache (wiring/runtime_settings.py listens). Payload:
# credential_payload(owner, provider).
LLM_CREDENTIALS_CHANNEL = "llm_credentials_changed"
GLOBAL_OWNER = "global"


def credential_scope(owner_user_id: str | None, provider: str) -> str:
    """
    "<owner or global>:<provider>": a row's identity, used as its AES-GCM
    associated data and as its change notification's payload.
    """

    return f"{owner_user_id or GLOBAL_OWNER}:{provider}"


def _owned_by(owner_user_id: str | None) -> ColumnElement[bool]:
    column = LLMProviderSetting.owner_user_id
    return column.is_(None) if owner_user_id is None else column == owner_user_id


@dataclass(frozen=True, slots=True)
class UserKeyRow:
    """A user's own key as an admin may see it: who, which provider, last 4."""

    user_id: str
    email: str | None
    provider: str
    api_key_fingerprint: str
    updated_at: datetime


class LLMProviderSettingRepository(BaseRepository[LLMProviderSetting]):
    _model = LLMProviderSetting

    async def list_all(self) -> list[LLMProviderSetting]:
        """Every row, global and per user (startup check, rotation)."""

        result = await self._session.execute(select(LLMProviderSetting))
        return list(result.scalars().all())

    async def list_for(self, owner_user_id: str | None) -> list[LLMProviderSetting]:
        """The global rows (None), or one user's."""

        result = await self._session.execute(
            select(LLMProviderSetting).where(_owned_by(owner_user_id))
        )
        return list(result.scalars().all())

    async def get(self, *, owner_user_id: str | None, provider: str) -> LLMProviderSetting | None:
        result = await self._session.execute(
            select(LLMProviderSetting).where(
                _owned_by(owner_user_id), LLMProviderSetting.provider == provider
            )
        )
        return result.scalar_one_or_none()

    async def write(
        self,
        *,
        owner_user_id: str | None,
        provider: str,
        sealed: SealedCredential,
        fingerprint: str,
        expected_version: int,
        updated_by: str | None,
    ) -> int | None:
        """
        Store the sealed key if the row is still at ``expected_version`` (0:
        no row yet). Returns the new version, or None when the version is stale.
        """

        values = {
            "encrypted_api_key": sealed.ciphertext,
            "api_key_nonce": sealed.nonce,
            "api_key_version": sealed.key_version,
            "api_key_fingerprint": fingerprint,
            "updated_by": updated_by,
        }
        if expected_version == 0:
            try:
                async with self._session.begin_nested():
                    await self._session.execute(
                        insert(LLMProviderSetting).values(
                            owner_user_id=owner_user_id,
                            provider=provider,
                            version=1,
                            **values,
                        )
                    )
            except IntegrityError:
                return None
            return 1

        result = await self._session.execute(
            update(LLMProviderSetting)
            .where(
                _owned_by(owner_user_id),
                LLMProviderSetting.provider == provider,
                LLMProviderSetting.version == expected_version,
            )
            .values(version=LLMProviderSetting.version + 1, **values)
            .returning(LLMProviderSetting.version)
        )
        return result.scalar_one_or_none()

    async def reseal(
        self, *, setting_id: str, expected_version: int, sealed: SealedCredential
    ) -> int | None:
        """
        Replace a row's ciphertext with the same key sealed under another
        master key version (rotation), if the row is still at
        ``expected_version``. The fingerprint and ``updated_at`` stay as
        they are: the key itself didn't change. Returns the new version, or
        None when the row changed or is gone.
        """

        result = await self._session.execute(
            update(LLMProviderSetting)
            .where(
                LLMProviderSetting.id == setting_id,
                LLMProviderSetting.version == expected_version,
            )
            .values(
                encrypted_api_key=sealed.ciphertext,
                api_key_nonce=sealed.nonce,
                api_key_version=sealed.key_version,
                version=LLMProviderSetting.version + 1,
                updated_at=LLMProviderSetting.updated_at,
            )
            .returning(LLMProviderSetting.version)
        )
        return result.scalar_one_or_none()

    async def remove(
        self, *, owner_user_id: str | None, provider: str, expected_version: int | None
    ) -> str | None:
        """
        Delete the row if still at ``expected_version`` (None: any version,
        an admin revocation). Returns the deleted key's fingerprint, or None
        when the version is stale or there is no row.
        """

        conditions = [_owned_by(owner_user_id), LLMProviderSetting.provider == provider]
        if expected_version is not None:
            conditions.append(LLMProviderSetting.version == expected_version)
        result = await self._session.execute(
            delete(LLMProviderSetting)
            .where(*conditions)
            .returning(LLMProviderSetting.api_key_fingerprint)
        )
        return result.scalar_one_or_none()

    async def list_user_keys(self, *, offset: int, limit: int) -> tuple[list[UserKeyRow], int]:
        """Users' own keys (never the global ones), newest first, for an admin."""

        owned = LLMProviderSetting.owner_user_id.is_not(None)
        total = await self._session.scalar(
            select(func.count()).select_from(LLMProviderSetting).where(owned)
        )
        rows = await self._session.execute(
            select(
                LLMProviderSetting.owner_user_id,
                User.email,
                LLMProviderSetting.provider,
                LLMProviderSetting.api_key_fingerprint,
                LLMProviderSetting.updated_at,
            )
            .join(User, User.id == LLMProviderSetting.owner_user_id)
            .where(owned)
            .order_by(LLMProviderSetting.updated_at.desc(), LLMProviderSetting.id)
            .offset(offset)
            .limit(limit)
        )
        return [
            UserKeyRow(
                user_id=row.owner_user_id,
                email=row.email,
                provider=row.provider,
                api_key_fingerprint=row.api_key_fingerprint,
                updated_at=row.updated_at,
            )
            for row in rows.all()
        ], int(total or 0)

    async def notify_changed(self, *, owner_user_id: str | None, provider: str) -> None:
        """
        Tell every worker the key changed (delivered on commit, not at all
        on rollback). A no-op elsewhere (SQLite in unit tests).
        """

        if self._session.bind.dialect.name != "postgresql":
            return
        await self._session.execute(
            text("SELECT pg_notify(:channel, :payload)"),
            {
                "channel": LLM_CREDENTIALS_CHANNEL,
                "payload": credential_scope(owner_user_id, provider),
            },
        )


class LLMProviderSettingsAuditLogRepository(BaseRepository[LLMProviderSettingsAuditLog]):
    _model = LLMProviderSettingsAuditLog

    async def add(
        self,
        *,
        owner_user_id: str | None,
        actor_user_id: str | None,
        provider: str,
        action: str,
        api_key_fingerprint: str | None,
        request_id: str | None,
    ) -> None:
        self._session.add(
            LLMProviderSettingsAuditLog(
                owner_user_id=owner_user_id,
                actor_user_id=actor_user_id,
                provider=provider,
                action=action,
                api_key_fingerprint=api_key_fingerprint,
                request_id=request_id,
            )
        )
        await self.flush()
