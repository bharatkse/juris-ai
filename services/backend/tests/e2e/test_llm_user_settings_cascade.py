"""
Deleting a user deletes their own LLM settings on Postgres (the unit
database is SQLite, which doesn't enforce foreign keys): their provider
keys (llm_provider_settings, owner_user_id ON DELETE CASCADE) and role
choices (user_llm_role_settings, user_id ON DELETE CASCADE). The audit
log keeps its rows with the user set to NULL. Another user's rows and
the global key are untouched.

Every row this test writes is tagged with its own users or ids and
deleted by those only.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest_asyncio
from sqlalchemy import delete, select

from adapters.persistence.sqlalchemy.models.llm_provider_setting import (
    LLMProviderSetting,
    LLMProviderSettingsAuditLog,
)
from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.models.user_llm_role_setting import UserLLMRoleSetting
from adapters.persistence.sqlalchemy.session import dispose_engine, session_factory


@dataclass
class _Users:
    gone: str
    kept: str
    audit_ids: list[str]


def _key_row(owner: str, provider: str = "xai") -> LLMProviderSetting:
    return LLMProviderSetting(
        owner_user_id=owner,
        provider=provider,
        # Opaque bytes: nothing decrypts them here.
        encrypted_api_key=os.urandom(32),
        api_key_nonce=os.urandom(12),
        api_key_version=1,
        api_key_fingerprint="WXYZ",
    )


@pytest_asyncio.fixture
async def users() -> AsyncIterator[_Users]:
    # See tests/e2e/conftest.py: the shared engine may hold connections
    # from another test's event loop.
    await dispose_engine()
    tag = uuid.uuid4().hex[:8]
    created = [
        User(email=f"llm-cascade-{label}-{tag}@example.com", password_hash="x")
        for label in ("gone", "kept")
    ]
    async with session_factory() as session:
        session.add_all(created)
        await session.commit()
    ids = _Users(gone=created[0].id, kept=created[1].id, audit_ids=[])
    try:
        yield ids
    finally:
        async with session_factory() as session:
            user_ids = [ids.gone, ids.kept]
            await session.execute(
                delete(LLMProviderSettingsAuditLog).where(
                    LLMProviderSettingsAuditLog.id.in_(ids.audit_ids)
                )
            )
            await session.execute(
                delete(UserLLMRoleSetting).where(UserLLMRoleSetting.user_id.in_(user_ids))
            )
            await session.execute(
                delete(LLMProviderSetting).where(LLMProviderSetting.owner_user_id.in_(user_ids))
            )
            await session.execute(delete(User).where(User.id.in_(user_ids)))
            await session.commit()
        await dispose_engine()


async def test_deleting_a_user_deletes_their_keys_and_role_choices(users: _Users) -> None:
    async with session_factory() as session:
        for owner in (users.gone, users.kept):
            session.add(_key_row(owner))
            session.add(
                UserLLMRoleSetting(user_id=owner, role="query", provider="xai", model="grok-4.7")
            )
        audit = LLMProviderSettingsAuditLog(
            owner_user_id=users.gone,
            actor_user_id=users.gone,
            provider="xai",
            action="set",
            api_key_fingerprint="WXYZ",
            request_id=f"req-cascade-{uuid.uuid4().hex[:8]}",
        )
        session.add(audit)
        await session.commit()
        users.audit_ids.append(audit.id)

    async with session_factory() as session:
        await session.execute(delete(User).where(User.id == users.gone))
        await session.commit()

    async with session_factory() as session:
        key_owners = (
            (
                await session.execute(
                    select(LLMProviderSetting.owner_user_id).where(
                        LLMProviderSetting.owner_user_id.in_([users.gone, users.kept])
                    )
                )
            )
            .scalars()
            .all()
        )
        role_owners = (
            (
                await session.execute(
                    select(UserLLMRoleSetting.user_id).where(
                        UserLLMRoleSetting.user_id.in_([users.gone, users.kept])
                    )
                )
            )
            .scalars()
            .all()
        )
        kept_audit = (
            await session.execute(
                select(LLMProviderSettingsAuditLog).where(
                    LLMProviderSettingsAuditLog.id == audit.id
                )
            )
        ).scalar_one()

    # The deleted user's rows went with them; the other user's stayed.
    assert key_owners == [users.kept]
    assert role_owners == [users.kept]
    # The audit trail stays, no longer naming the deleted user.
    assert (kept_audit.owner_user_id, kept_audit.actor_user_id) == (None, None)
    assert kept_audit.api_key_fingerprint == "WXYZ"
