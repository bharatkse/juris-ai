"""
Deleting a user deletes their own LLM settings on Postgres (the unit
database is SQLite, which doesn't enforce foreign keys): their role picks
(user_llm_role_settings, user_id ON DELETE CASCADE). The key audit log
keeps its rows with the actor set to NULL. Another user's picks and the
model they point at are untouched.

The cached picks (Redis juris:llm:user_roles:{user_id}) aren't deleted
with the user: there is no user-delete path in the application, and the
entry expires with its TTL (1 h).

Every row this test writes is tagged with its own users or ids and
deleted by those only.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import pytest_asyncio
from sqlalchemy import delete, select

from adapters.persistence.sqlalchemy.models.llm_provider_model import LLMProviderModel
from adapters.persistence.sqlalchemy.models.llm_provider_setting import (
    LLMProviderSettingsAuditLog,
)
from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.models.user_llm_role_setting import UserLLMRoleSetting
from adapters.persistence.sqlalchemy.session import dispose_engine, session_factory
from core.utils.datetime import utcnow


@dataclass
class _Rows:
    gone: str
    kept: str
    model_id: str
    audit_ids: list[str] = field(default_factory=list)


@pytest_asyncio.fixture
async def rows() -> AsyncIterator[_Rows]:
    # See tests/e2e/conftest.py: the shared engine may hold connections
    # from another test's event loop.
    await dispose_engine()
    tag = uuid.uuid4().hex[:8]
    created = [
        User(email=f"llm-cascade-{label}-{tag}@example.com", password_hash="x")
        for label in ("gone", "kept")
    ]
    now = utcnow()
    model = LLMProviderModel(
        provider="xai",
        model=f"e2e-cascade-{tag}",
        status="ready",
        first_seen_at=now,
        last_seen_at=now,
    )
    async with session_factory() as session:
        session.add_all([*created, model])
        await session.commit()
    ids = _Rows(gone=created[0].id, kept=created[1].id, model_id=model.id)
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
            await session.execute(delete(User).where(User.id.in_(user_ids)))
            await session.execute(
                delete(LLMProviderModel).where(LLMProviderModel.id == ids.model_id)
            )
            await session.commit()
        await dispose_engine()


async def test_deleting_a_user_deletes_their_role_picks(rows: _Rows) -> None:
    async with session_factory() as session:
        for user_id in (rows.gone, rows.kept):
            session.add(UserLLMRoleSetting(user_id=user_id, role="query", model_id=rows.model_id))
        audit = LLMProviderSettingsAuditLog(
            actor_user_id=rows.gone,
            provider="xai",
            action="set",
            api_key_fingerprint="WXYZ",
            request_id=f"req-cascade-{uuid.uuid4().hex[:8]}",
        )
        session.add(audit)
        await session.commit()
        rows.audit_ids.append(audit.id)

    async with session_factory() as session:
        await session.execute(delete(User).where(User.id == rows.gone))
        await session.commit()

    async with session_factory() as session:
        pickers = (
            await session.scalars(
                select(UserLLMRoleSetting.user_id).where(
                    UserLLMRoleSetting.user_id.in_([rows.gone, rows.kept])
                )
            )
        ).all()
        kept_audit = await session.get(LLMProviderSettingsAuditLog, audit.id)
        model = await session.get(LLMProviderModel, rows.model_id)

    # The deleted user's picks went with them; the other user's stayed.
    assert pickers == [rows.kept]
    assert model is not None
    # The audit trail stays, no longer naming the deleted user.
    assert kept_audit is not None
    assert kept_audit.actor_user_id is None
    assert kept_audit.api_key_fingerprint == "WXYZ"
