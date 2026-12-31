"""
Compare what the old policy sources allowed with what the access policy
allows, on this database. Read-only; prints every difference and how many
accounts it affects. `make authz-compare`.

Old: roles + role_permission_grants, agent_policies (tables nothing reads any
more, kept until they are dropped), and the agent actions RBACPolicy had in
code. Remove this command together with the tables.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Mapping
from dataclasses import dataclass

from juris_authz import PolicyEngine
from sqlalchemy import func, select, text

from adapters.persistence.sqlalchemy.models.agent_policy import AgentPolicyModel
from adapters.persistence.sqlalchemy.models.role import RoleModel
from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.session import engine, session_factory
from agentic.tools.constants import GATED_TOOLS
from core.enums import ActionTypeEnum
from wiring.factories.access_policy import feature_flags, get_policy_engine

# The agents RBACPolicy.default() let send.
_OLD_SENDING_AGENTS = frozenset({"legal", "contract"})
_SETTINGS = ActionTypeEnum.MANAGE_SETTINGS.value
# Didn't exist then, so there is nothing to compare.
_NEW_ACTIONS = frozenset({ActionTypeEnum.READ_AUDIT, ActionTypeEnum.MANAGE_SENDS})


@dataclass(frozen=True, slots=True)
class OldPolicy:
    # Enabled rows only; a disabled one granted nothing.
    roles: Mapping[str, frozenset[str]]
    agents: Mapping[str, frozenset[str]]
    # SETTINGS_OPEN_TO_ALL_USERS, on by default.
    settings_open_to_all: bool = True

    def may(self, role: str, permission: str) -> bool:
        if permission == _SETTINGS and self.settings_open_to_all:
            return True
        return permission in self.roles.get(role, frozenset())

    def may_use(self, role: str, agent: str, tool: str) -> bool:
        if tool not in self.agents.get(agent, frozenset()):
            return False
        # Only a gated send was checked against the user's role.
        return tool not in GATED_TOOLS or (
            agent in _OLD_SENDING_AGENTS and self.may(role, ActionTypeEnum.SEND.value)
        )


@dataclass(frozen=True, slots=True)
class Difference:
    role: str
    what: str
    gained: bool


def compare(
    *, old: OldPolicy, new: PolicyEngine, flags: Mapping[str, bool], roles: frozenset[str]
) -> tuple[list[Difference], int]:
    """The differences, and how many decisions were compared."""

    policy = new.policy
    agents = sorted({*policy.agents, *old.agents})
    tools = sorted({*policy.tools, *(tool for names in old.agents.values() for tool in names)})
    differences: list[Difference] = []
    compared = 0

    for role in sorted(roles):
        actions = new.allowed_actions(role=role, attributes=flags)
        for permission in (a.value for a in ActionTypeEnum if a not in _NEW_ACTIONS):
            compared += 1
            now = permission in actions
            if old.may(role, permission) is not now:
                differences.append(Difference(role, permission, now))
        for agent in agents:
            allowed = new.allowed_tools(role=role, agent=agent, attributes=flags)
            for tool in tools:
                compared += 1
                now = tool in allowed
                if old.may_use(role, agent, tool) is not now:
                    differences.append(Difference(role, f"{agent} agent: {tool}", now))
    return differences, compared


async def _main() -> int:
    new = get_policy_engine()
    try:
        async with session_factory() as session:
            await session.execute(text("SET TRANSACTION READ ONLY"))
            accounts = dict(
                (await session.execute(select(User.role, func.count()).group_by(User.role)))
                .tuples()
                .all()
            )
            role_rows = (await session.scalars(select(RoleModel))).all()
            agent_rows = (await session.scalars(select(AgentPolicyModel))).all()
            old = OldPolicy(
                roles={r.name: frozenset(r.permission_names) for r in role_rows if r.enabled},
                agents={a.agent_id: frozenset(a.allowed_tools) for a in agent_rows if a.enabled},
                settings_open_to_all="--settings-were-locked" not in sys.argv[1:],
            )
    finally:
        await engine.dispose()

    if not role_rows or not agent_rows:
        print("The old tables are empty: this database never ran the old policy.")
        return 0

    roles = frozenset({*new.policy.roles, *(r.name for r in role_rows), *accounts, "(unknown)"})
    differences, compared = compare(old=old, new=new, flags=feature_flags(), roles=roles)

    print(f"Policy {new.policy.version[:12]}, flags {feature_flags()}")
    print(f"Compared {compared} decisions for {len(roles)} roles: {len(differences)} differ.")
    for difference in differences:
        print(
            f"  {'gains' if difference.gained else 'LOSES'}  role '{difference.role}' "
            f"({accounts.get(difference.role, 0)} accounts)  {difference.what}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
