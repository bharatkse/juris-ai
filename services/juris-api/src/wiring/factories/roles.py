"""
Default user roles, seeded at startup.

The database is the source of truth for roles and their grants
(adapters/persistence/sqlalchemy/models/role.py). This makes sure each
default role exists and grants at least its default permissions, on every
startup: a missing role is created, a missing default grant is added. So a
permission added to a default role here reaches existing databases on the
next start, with no data migration.

It only adds. A grant an admin added stays, and so does a disabled role.
The defaults are a minimum: a default grant an admin revoked comes back on
the next start. (A roles UI that lets an admin revoke a default needs a
"revoked default" marker the seeder honours; there is none yet.)
seed_default_agent_policies(), by contrast, rewrites its rows.

- member (the users.role default, core.constants.DEFAULT_USER_ROLE):
  research plus send. Safe to grant broadly because every send is a gated
  tool call that runs only after the same user approves that exact
  message; RBAC is the coarse gate, not the safety boundary.
- reader: research only; requests classified SEND are refused.
- admin: member's permissions plus manage_settings (the runtime settings
  admin API and UI). Nobody gets it by default: an operator sets
  users.role = 'admin' (services/juris-api/docs/configuration.md).
"""

from __future__ import annotations

from adapters.observability.logger import get_logger
from adapters.persistence.sqlalchemy.repositories.role import RoleRepository
from adapters.persistence.sqlalchemy.session import session_factory
from core.constants import ADMIN_USER_ROLE, DEFAULT_USER_ROLE, READER_USER_ROLE
from core.enums import ActionTypeEnum

logger = get_logger(__name__)

_RESEARCH = [
    ActionTypeEnum.READ.value,
    ActionTypeEnum.ANALYZE.value,
    ActionTypeEnum.GENERATE.value,
]

DEFAULT_ROLES: dict[str, list[str]] = {
    DEFAULT_USER_ROLE: [*_RESEARCH, ActionTypeEnum.SEND.value],
    READER_USER_ROLE: list(_RESEARCH),
    ADMIN_USER_ROLE: [*_RESEARCH, ActionTypeEnum.SEND.value, ActionTypeEnum.MANAGE_SETTINGS.value],
}


async def seed_default_roles() -> None:
    """
    Create each missing default role and add each missing default grant.
    Idempotent; never removes a grant or changes ``enabled``.
    """

    async with session_factory() as session:
        repository = RoleRepository(session=session)

        added = {
            name: granted
            for name, permissions in DEFAULT_ROLES.items()
            if (granted := await repository.ensure_grants(name=name, permissions=permissions))
        }

        await session.commit()

    logger.info(
        "Seeded default user roles.",
        extra={"added_grants": added, "default_roles": list(DEFAULT_ROLES)},
    )
