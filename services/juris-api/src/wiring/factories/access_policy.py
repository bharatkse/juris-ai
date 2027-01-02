"""
Access policy composition: packages/authz's engine with the API's own facts.
"""

from __future__ import annotations

from functools import lru_cache

from juris_authz import PolicyEngine, load_policy

from adapters.persistence.sqlalchemy.repositories.user import UserRepository
from adapters.persistence.sqlalchemy.session import session_factory
from agentic.policy.agent_policy import AccessPolicyProvider
from application.authorization.rbac.resolver import RBACService
from config.settings import get_settings


@lru_cache
def get_policy_engine() -> PolicyEngine:
    """One per process. Raises PolicyError, and so stops the start, if invalid."""

    return PolicyEngine(load_policy())


def feature_flags() -> dict[str, bool]:
    """The value of every attribute policy.yaml declares."""

    flags = get_settings().agent_policy
    return {
        "messaging_tools": flags.ENABLE_MESSAGING_TOOLS,
        "legal_web_research": flags.ENABLE_WEB_RESEARCH_FOR_LEGAL,
    }


async def _role_of(user_id: str) -> str | None:
    # A session of its own: this outlives any request.
    async with session_factory() as session:
        return await UserRepository(session=session).get_role(user_id)


def create_rbac() -> RBACService:
    return RBACService(engine=get_policy_engine(), role_of=_role_of, flags=feature_flags)


def create_agent_policy_provider() -> AccessPolicyProvider:
    return AccessPolicyProvider(access=create_rbac())
