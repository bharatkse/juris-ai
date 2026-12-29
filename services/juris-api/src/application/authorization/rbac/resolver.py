"""
Who may do what: the one place the API asks the access policy.

The policy (packages/authz, policy.yaml) says what each role and agent may do.
This service adds what only the API knows, and reads it for every question: the
user's role (users.role) and the feature flags. So a changed role or flag
applies to the next request.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping

from juris_authz import AccessRequest, PolicyEngine

from adapters.observability.logger import get_logger
from application.authorization.rbac.protocols import RBACResolverProtocol
from core.dto.authorization import (
    ApplicationAuthorizationRequestDTO,
    AuthorizationRequestDTO,
)
from core.enums import ActionTypeEnum

logger = get_logger(__name__)


class RBACService(RBACResolverProtocol):
    """
    Denies whatever the policy doesn't allow, an unknown user or role included.

    This service does not:
    - analyze capabilities,
    - evaluate approval requirements,
    - create approvals,
    - execute actions.
    """

    def __init__(
        self,
        *,
        engine: PolicyEngine,
        role_of: Callable[[str], Awaitable[str | None]],
        flags: Callable[[], Mapping[str, bool]],
    ) -> None:
        self._engine = engine
        self._role_of = role_of
        self._flags = flags

    @property
    def policy_version(self) -> str:
        return self._engine.policy.version

    async def role_of(self, *, user_id: str) -> str | None:
        """The user's role as stored now, or None if the user doesn't exist."""

        return await self._role_of(user_id)

    async def has_permission(
        self,
        *,
        user_id: str,
        permission: ActionTypeEnum,
    ) -> bool:
        """Whether the user's role allows ``permission``, e.g. manage_settings."""

        return permission.value in await self._allowed_actions(user_id)

    async def check_intent(
        self,
        request: ApplicationAuthorizationRequestDTO,
    ) -> bool:
        """
        Check whether the user may request all identified
        capabilities before planning.
        """

        if not request.capabilities:
            return True

        allowed = await self._allowed_actions(request.user_id)
        return all(capability.value in allowed for capability in request.capabilities)

    async def check_action(
        self,
        request: AuthorizationRequestDTO,
    ) -> bool:
        """
        Check a concrete tool call just before it runs: the user's role, the
        agent's tools and the feature flags, all as they are now. An approval
        given earlier doesn't replace any of them.
        """

        # An action without a tool is no tool call; "" is no known tool.
        decision = self._engine.decide(
            AccessRequest(
                role=await self._role_of(request.user_id),
                action=request.action_type.value,
                agent=request.agent_id,
                tool=request.tool_name or "",
                attributes=self._flags(),
            )
        )
        if not decision.allowed:
            logger.warning(
                "Access policy refused an action.",
                extra={
                    "operation": "check_action",
                    "user_id": request.user_id,
                    "agent_id": request.agent_id,
                    "tool_name": request.tool_name,
                    "reason": decision.reason,
                    "rule_id": decision.rule_id,
                },
            )
        return decision.allowed

    async def allowed_tools(self, *, user_id: str | None, agent_id: str) -> frozenset[str] | None:
        """
        The tools the agent may use for this user; None if the policy doesn't
        know the agent.
        """

        if agent_id not in self._engine.policy.agents:
            return None
        return self._engine.allowed_tools(
            role=await self._role_of(user_id) if user_id else None,
            agent=agent_id,
            attributes=self._flags(),
        )

    async def _allowed_actions(self, user_id: str) -> frozenset[str]:
        return self._engine.allowed_actions(
            role=await self._role_of(user_id), attributes=self._flags()
        )
