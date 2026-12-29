"""
A provider only the spec knows about can be stored on real Postgres: every
table with a provider column takes the made-up "acme" and gives it back, and
no column type, CHECK or trigger lists the providers. So onboarding one needs
no migration (docs/llm/ONBOARDING_PROVIDER.md).

Every row is tagged with this test's own provider id or user and deleted by
those only.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta

import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import delete, select, text

from adapters.credentials.encrypted_store import EncryptedCredentialStore
from adapters.persistence.sqlalchemy.models.llm_call_token_usage import LLMCallTokenUsage
from adapters.persistence.sqlalchemy.models.llm_provider_model import LLMProviderModel
from adapters.persistence.sqlalchemy.models.llm_provider_setting import (
    LLMProviderSetting,
    LLMProviderSettingsAuditLog,
)
from adapters.persistence.sqlalchemy.models.llm_provider_sync_state import LLMProviderSyncState
from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.models.user_llm_role_setting import UserLLMRoleSetting
from adapters.persistence.sqlalchemy.repositories.llm_call_token_usage import (
    LLMCallTokenUsageRepository,
)
from adapters.persistence.sqlalchemy.repositories.llm_provider_setting import (
    LLMProviderSettingRepository,
    LLMProviderSettingsAuditLogRepository,
)
from adapters.persistence.sqlalchemy.session import dispose_engine, session_factory
from adapters.security.credential_crypto import StorageCipher
from core.token_usage import LLMCallTokenUsageDTO
from core.utils.datetime import utcnow

KEY = "acme-e2e-key-4242"
# Every table that stores a provider id.
TABLES = (
    LLMCallTokenUsage,
    LLMProviderModel,
    LLMProviderSetting,
    LLMProviderSettingsAuditLog,
    LLMProviderSyncState,
)


@dataclass(frozen=True)
class _Mine:
    provider: str
    user_id: str


@pytest_asyncio.fixture
async def mine() -> AsyncIterator[_Mine]:
    await dispose_engine()
    tag = uuid.uuid4().hex[:8]
    user = User(email=f"llm-acme-{tag}@example.com", password_hash="x")
    async with session_factory() as session:
        session.add(user)
        await session.commit()
    rows = _Mine(provider=f"acme-e2e-{tag}", user_id=user.id)
    try:
        yield rows
    finally:
        async with session_factory() as session:
            await session.execute(
                delete(UserLLMRoleSetting).where(UserLLMRoleSetting.user_id == rows.user_id)
            )
            for table in TABLES:
                await session.execute(delete(table).where(table.provider == rows.provider))
            await session.execute(delete(User).where(User.id == rows.user_id))
            await session.commit()
        await dispose_engine()


async def test_a_new_provider_is_saved_and_read_back(mine: _Mine) -> None:
    store = EncryptedCredentialStore(
        session_factory=session_factory,
        cipher=StorageCipher(app_secret=SecretStr("e2e-acme-app-secret-0123456789")),
        env_keys={},
        ttl_seconds=60,
    )
    now = utcnow()
    async with session_factory() as session:
        await LLMProviderSettingRepository(session=session).put(
            provider=mine.provider,
            sealed=store.seal(mine.provider, SecretStr(KEY)),
            fingerprint=KEY[-4:],
            updated_by=mine.user_id,
        )
        await LLMProviderSettingsAuditLogRepository(session=session).add(
            actor_user_id=mine.user_id,
            provider=mine.provider,
            action="set",
            api_key_fingerprint=KEY[-4:],
            request_id=None,
        )
        model = LLMProviderModel(
            provider=mine.provider,
            model="acme/large-1",
            status="ready",
            first_seen_at=now,
            last_seen_at=now,
        )
        session.add_all([model, LLMProviderSyncState(provider=mine.provider)])
        await session.flush()
        session.add(UserLLMRoleSetting(user_id=mine.user_id, role="query", model_id=model.id))
        await LLMCallTokenUsageRepository(session=session).add_many(
            [
                LLMCallTokenUsageDTO(
                    user_id=mine.user_id,
                    conversation_id=None,
                    request_id=f"req-{mine.provider}",
                    role="query",
                    provider=mine.provider,
                    model="acme/large-1",
                    status="ok",
                    latency_ms=5,
                    created_at=now,
                    total_tokens=7,
                )
            ]
        )
        await session.commit()

    async with session_factory() as session:
        for table in TABLES:
            saved = (
                await session.scalars(select(table.provider).where(table.provider == mine.provider))
            ).all()
            assert saved == [mine.provider], table.__tablename__
        picked = await session.scalar(
            select(LLMProviderModel.provider)
            .join(UserLLMRoleSetting, UserLLMRoleSetting.model_id == LLMProviderModel.id)
            .where(UserLLMRoleSetting.user_id == mine.user_id)
        )
        [query], _ = await LLMCallTokenUsageRepository(session=session).queries_between(
            user_id=mine.user_id,
            start=now - timedelta(minutes=1),
            end=now + timedelta(minutes=1),
            limit=5,
        )
    assert picked == mine.provider
    assert (query.total_tokens, query.quota_tokens) == (7, 7)
    assert (await store.get_api_key(mine.provider)).key.get_secret_value() == KEY


async def test_no_type_or_check_in_the_database_lists_the_providers() -> None:
    await dispose_engine()
    async with session_factory() as session:
        columns = (
            await session.execute(
                text(
                    "SELECT table_name, data_type FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND column_name = 'provider'"
                )
            )
        ).all()
        checks = (
            await session.scalars(
                text(
                    "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c "
                    "JOIN pg_class t ON t.oid = c.conrelid "
                    "WHERE c.contype = 'c' AND t.relname LIKE '%llm%'"
                )
            )
        ).all()
        labels = (await session.scalars(text("SELECT enumlabel FROM pg_enum"))).all()
    await dispose_engine()

    # A new table with a provider column belongs in TABLES above.
    assert {table for table, _ in columns} == {table.__tablename__ for table in TABLES}
    assert {data_type for _, data_type in columns} == {"character varying"}
    named = {"groq", "xai", "anthropic"}
    assert not [check for check in checks if "provider" in check or any(n in check for n in named)]
    assert not named & {label.lower() for label in labels}
