"""
Changes a user's role, and records who did it and why.

For the operator commands (wiring/cli/user_roles.py): no route changes a role.
A change and its record are one transaction, committed here. Changes run one
at a time, across processes, so that two of them can't each see the other's
admin and leave none.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.models.user_role_change import UserRoleChange
from core.constants import ADMIN_USER_ROLE
from core.exceptions.authorization import RoleChangeRefusedError

_LOCK = "juris:user_roles"


@dataclass(frozen=True, slots=True)
class Account:
    user_id: str
    email: str
    role: str
    is_active: bool
    registered_at: datetime


class UserRoleService:
    def __init__(self, *, session: AsyncSession, roles: tuple[str, ...]) -> None:
        """roles: the ones the access policy knows."""

        self._session = session
        self._roles = roles

    async def find(self, *, email: str) -> Account:
        """The account registered with this address, in any letter case."""

        users = (
            await self._session.scalars(
                select(User).where(func.lower(User.email) == email.strip().lower())
            )
        ).all()
        if not users:
            raise RoleChangeRefusedError("No account is registered with this email address.")
        if len(users) > 1:
            raise RoleChangeRefusedError("Several accounts differ only in letter case.")
        (user,) = users
        return Account(
            user_id=user.id,
            email=user.email,
            role=user.role,
            is_active=bool(user.is_active),
            registered_at=user.created_at,
        )

    async def active_admins(self, *, besides: str | None = None) -> int:
        """How many active admins there are, not counting the user ``besides``."""

        statement = (
            select(func.count())
            .select_from(User)
            .where(User.role == ADMIN_USER_ROLE, User.is_active.is_(True))
        )
        if besides is not None:
            statement = statement.where(User.id != besides)
        return await self._session.scalar(statement) or 0

    async def change(
        self,
        *,
        account: Account,
        new_role: str,
        changed_by: str,
        reason: str,
        only_first_admin: bool = False,
    ) -> None:
        """
        ``account`` as find() returned it: refused if its role changed since.
        Also refused: an unknown role, no change, no reason, taking the role
        from the last active admin, and with ``only_first_admin``, when there
        already is one.
        """

        if new_role not in self._roles:
            raise RoleChangeRefusedError(f"Unknown role. Roles: {', '.join(self._roles)}.")
        if not reason.strip() or not changed_by.strip():
            raise RoleChangeRefusedError("A role change needs a reason and who makes it.")

        try:
            # Held until the transaction ends.
            await self._session.execute(
                select(func.pg_advisory_xact_lock(func.hashtextextended(_LOCK, 0)))
            )
            user = await self._session.scalar(
                select(User)
                .where(User.id == account.user_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if user is None or user.role != account.role:
                raise RoleChangeRefusedError("The account changed meanwhile. Run it again.")
            if user.role == new_role:
                raise RoleChangeRefusedError(f"The account already has the role '{new_role}'.")
            if new_role == ADMIN_USER_ROLE and not user.is_active:
                raise RoleChangeRefusedError("The account is not active.")
            if only_first_admin and await self.active_admins():
                raise RoleChangeRefusedError(
                    "There already is an active admin. Pass ADDITIONAL=1 to add another."
                )
            if (
                user.role == ADMIN_USER_ROLE
                and user.is_active
                and not await self.active_admins(besides=user.id)
            ):
                raise RoleChangeRefusedError(
                    "This is the last active admin. Make another account admin first."
                )

            self._session.add(
                UserRoleChange(
                    user_id=user.id,
                    old_role=user.role,
                    new_role=new_role,
                    changed_by=changed_by.strip(),
                    reason=reason.strip(),
                )
            )
            user.role = new_role
            await self._session.commit()
        except BaseException:
            await self._session.rollback()
            raise
