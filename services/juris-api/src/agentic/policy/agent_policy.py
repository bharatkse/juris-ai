"""
Agent policy resolution.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Protocol

from agentic.policy.schemas import AgentPolicy
from core.request_context import current_request_context


class AgentPolicyProvider(ABC):
    """
    Resolves the policy for an agent.

    Implementations may load policies from configuration,
    a database, or another policy source.
    """

    @abstractmethod
    async def get_policy(
        self,
        *,
        agent_id: str,
    ) -> AgentPolicy:
        """Return the policy applicable to an agent."""
        raise NotImplementedError


class StaticAgentPolicyProvider(AgentPolicyProvider):
    """
    Policy provider backed by immutable configuration.

    The provider does not mutate policies during execution.
    """

    def __init__(
        self,
        *,
        policies: dict[str, AgentPolicy],
    ) -> None:
        self._policies = dict(policies)

    async def get_policy(
        self,
        *,
        agent_id: str,
    ) -> AgentPolicy:
        policy = self._policies.get(agent_id)

        if policy is None:
            raise AgentPolicyNotFoundError(agent_id)

        return policy


class ToolAccess(Protocol):
    """RBACService (application/authorization/rbac/resolver.py)."""

    async def allowed_tools(
        self, *, user_id: str | None, agent_id: str
    ) -> frozenset[str] | None: ...


class AccessPolicyProvider(AgentPolicyProvider):
    """
    The access policy (packages/authz) for the user of the current request.

    An agent gets the tools the policy gives it, less those the user's role
    may not use. With no user, or an unknown role, that is none.

    allowed_agents, allow_delegation and require_citations are not in the
    policy: they keep their defaults (none, off, off).
    """

    def __init__(self, *, access: ToolAccess) -> None:
        self._access = access

    async def get_policy(
        self,
        *,
        agent_id: str,
    ) -> AgentPolicy:
        context = current_request_context()
        tools = await self._access.allowed_tools(
            user_id=context.user_id if context is not None else None,
            agent_id=agent_id,
        )

        if tools is None:
            raise AgentPolicyNotFoundError(agent_id)

        return AgentPolicy(agent_id=agent_id, allowed_tools=tools)


class AgentPolicyNotFoundError(LookupError):
    """Raised when an agent has no configured policy."""

    def __init__(self, agent_id: str) -> None:
        super().__init__(f"No agent policy configured for agent '{agent_id}'.")
