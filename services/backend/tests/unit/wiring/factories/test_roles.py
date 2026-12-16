"""
Default role seeding: creates missing roles and adds missing default
grants, on SQLite through the real repository. Idempotent; only adds.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from adapters.persistence.sqlalchemy.base import Base
from adapters.persistence.sqlalchemy.models.role import RoleModel, RolePermissionGrant
from adapters.persistence.sqlalchemy.repositories.role import RoleRepository
from core.constants import DEFAULT_USER_ROLE
from core.enums import ActionTypeEnum
from wiring.factories import roles as roles_module
from wiring.factories.roles import DEFAULT_ROLES, seed_default_roles

Factory = async_sessionmaker[AsyncSession]


@pytest_asyncio.fixture
async def factory(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Factory]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all,
            tables=[RoleModel.__table__, RolePermissionGrant.__table__],
        )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(roles_module, "session_factory", factory)
    yield factory
    await engine.dispose()


async def _rows(factory: Factory) -> set[tuple[str, bool, str | None]]:
    """(role name, enabled, permission) for every role and grant."""

    async with factory() as session:
        result = await session.execute(
            select(RoleModel.name, RoleModel.enabled, RolePermissionGrant.permission).outerjoin(
                RolePermissionGrant, RolePermissionGrant.role_id == RoleModel.id
            )
        )
        return {set(name, enabled, permission) for name, enabled, permission in result}


def _defaults() -> set[tuple[str, bool, str | None]]:
    return {
        (name, True, permission)
        for name, permissions in DEFAULT_ROLES.items()
        for permission in permissions
    }


def test_default_roles() -> None:
    assert DEFAULT_USER_ROLE == "member"
    assert set(DEFAULT_ROLES["member"]) == {"read", "analyze", "generate", "send"}
    assert set(DEFAULT_ROLES["reader"]) == {"read", "analyze", "generate"}
    assert set(DEFAULT_ROLES["admin"]) == {
        "read",
        "analyze",
        "generate",
        "send",
        "manage_settings",
    }


async def test_seeding_twice_gives_the_same_rows(factory: Factory) -> None:
    await seed_default_roles()
    first = await _rows(factory)
    await seed_default_roles()

    assert first == _defaults()
    assert await _rows(factory) == first


async def test_a_permission_added_to_a_default_role_is_granted_on_reseed(
    factory: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A role that already exists gets a new default grant: no data migration."""

    await seed_default_roles()
    monkeypatch.setitem(
        DEFAULT_ROLES, "reader", [*DEFAULT_ROLES["reader"], ActionTypeEnum.SEND.value]
    )

    await seed_default_roles()

    assert ("reader", True, "send") in await _rows(factory)


async def test_reseeding_keeps_an_added_grant_and_a_disabled_role(factory: Factory) -> None:
    await seed_default_roles()
    async with factory() as session:
        await RoleRepository(session=session).upsert(
            name="reader", permissions=[*DEFAULT_ROLES["reader"], "send"], enabled=False
        )
        await session.commit()

    await seed_default_roles()

    rows = await _rows(factory)
    assert {(enabled, permission) for name, enabled, permission in rows if name == "reader"} == {
        (False, permission) for permission in [*DEFAULT_ROLES["reader"], "send"]
    }


async def test_a_revoked_default_grant_comes_back(factory: Factory) -> None:
    """The defaults are a minimum (wiring/factories/roles.py)."""

    await seed_default_roles()
    async with factory() as session:
        await RoleRepository(session=session).upsert(name="member", permissions=["read"])
        await session.commit()

    await seed_default_roles()

    assert await _rows(factory) == _defaults()


@pytest.mark.parametrize("write", ["upsert", "ensure_grants"])
async def test_a_permission_that_is_not_an_action_type_is_refused(
    factory: Factory, write: str
) -> None:
    async with factory() as session:
        with pytest.raises(ValueError):
            await getattr(RoleRepository(session=session), write)(
                name="member", permissions=["read", "launch_missiles"]
            )
