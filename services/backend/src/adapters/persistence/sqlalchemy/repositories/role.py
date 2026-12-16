"""
User role repository.
"""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.models.role import RoleModel, RolePermissionGrant
from adapters.persistence.sqlalchemy.models.user import User
from core.enums import ActionTypeEnum
from core.utils.datetime import utcnow


def _checked(permissions: Iterable[str]) -> list[str]:
    """
    The permission names, sorted and de-duplicated; ValueError for a name
    that isn't an ActionTypeEnum value (grants are checked on write).
    """

    return sorted({ActionTypeEnum(name).value for name in permissions})


class RoleRepository:
    """
    Repository for user roles and their grants (role_permission_grants).

    get_for_user() is the one read path for permissions: every RBAC check
    (DatabaseRolePermissionProvider) goes through it -- the settings check,
    /capabilities, and the intent and action checks. The role's grants are
    loaded with it (RoleModel.grants is selectin).
    """

    def __init__(
        self,
        *,
        session: AsyncSession,
    ) -> None:
        self._session = session

    async def get_by_name(
        self,
        *,
        name: str,
    ) -> RoleModel | None:
        """
        Return the role named ``name``, or None if it doesn't exist.
        """

        result = await self._session.execute(
            select(RoleModel).where(
                RoleModel.name == name,
            )
        )

        return result.scalar_one_or_none()

    async def get_for_user(
        self,
        *,
        user_id: str,
    ) -> RoleModel | None:
        """
        Return the role row for the user's users.role, with its grants, or
        None when the user doesn't exist or their role has no row.
        """

        result = await self._session.execute(
            select(RoleModel).join(User, User.role == RoleModel.name).where(User.id == user_id)
        )

        return result.scalar_one_or_none()

    async def upsert(
        self,
        *,
        name: str,
        permissions: list[str],
        enabled: bool = True,
    ) -> RoleModel:
        """
        Create the role named ``name``, or replace its grants and enabled
        flag. For admin changes and tests; startup seeding uses
        ensure_grants(), which only adds.
        """

        wanted = _checked(permissions)
        role = await self.get_by_name(name=name)

        if role is None:
            role = RoleModel(name=name, enabled=enabled)
            self._session.add(role)
        role.enabled = enabled
        role.grants = [RolePermissionGrant(permission=permission) for permission in wanted]
        await self._session.flush()
        return role

    async def ensure_grants(
        self,
        *,
        name: str,
        permissions: list[str],
    ) -> list[str]:
        """
        Make sure the role named ``name`` exists (enabled, if it is
        created) and grants at least ``permissions``. Never removes a grant
        or changes ``enabled``. Returns the permissions it added.

        Safe to run from several workers at once: both inserts skip a row
        another one already wrote.
        """

        wanted = _checked(permissions)
        insert = (
            postgresql.insert if self._session.bind.dialect.name == "postgresql" else sqlite.insert
        )

        await self._session.execute(
            insert(RoleModel)
            .values(name=name, enabled=True)
            .on_conflict_do_nothing(index_elements=[RoleModel.name])
        )
        role_id = await self._session.scalar(select(RoleModel.id).where(RoleModel.name == name))
        held = set(
            await self._session.scalars(
                select(RolePermissionGrant.permission).where(RolePermissionGrant.role_id == role_id)
            )
        )
        missing = [permission for permission in wanted if permission not in held]

        if missing:
            now = utcnow()
            await self._session.execute(
                insert(RolePermissionGrant)
                .values(
                    [
                        {"role_id": role_id, "permission": permission, "created_at": now}
                        for permission in missing
                    ]
                )
                .on_conflict_do_nothing()
            )
        return missing
