"""
RBACService: the real access policy, with the user's role and the feature flags
given by the test. Both are read again for every question.
"""

from __future__ import annotations

import pytest
from juris_authz import PolicyEngine, load_policy

from application.authorization.rbac.resolver import RBACService
from core.dto.authorization import (
    ApplicationAuthorizationRequestDTO,
    AuthorizationRequestDTO,
)
from core.enums import ActionTypeEnum

USER = "user_" + "a" * 32
READ, SEND = ActionTypeEnum.READ, ActionTypeEnum.SEND


class Facts:
    """What the API knows about the user and the deployment."""

    def __init__(self) -> None:
        self.role: str | None = "member"
        self.flags = {"messaging_tools": True, "legal_web_research": True}
        self.asked_for: list[str] = []

    async def role_of(self, user_id: str) -> str | None:
        self.asked_for.append(user_id)
        return self.role


@pytest.fixture
def facts() -> Facts:
    return Facts()


@pytest.fixture
def rbac(facts: Facts) -> RBACService:
    return RBACService(
        engine=PolicyEngine(load_policy()), role_of=facts.role_of, flags=lambda: facts.flags
    )


def _intent(*capabilities: ActionTypeEnum) -> ApplicationAuthorizationRequestDTO:
    return ApplicationAuthorizationRequestDTO(user_id=USER, capabilities=list(capabilities))


def _call(
    tool: str | None = "email_send", action: ActionTypeEnum = SEND, agent: str = "legal"
) -> AuthorizationRequestDTO:
    return AuthorizationRequestDTO(user_id=USER, agent_id=agent, tool_name=tool, action_type=action)


async def test_intent_needs_every_capability(rbac: RBACService, facts: Facts) -> None:
    assert await rbac.check_intent(_intent(READ, SEND))
    assert facts.asked_for == [USER]

    facts.role = "reader"
    assert await rbac.check_intent(_intent(READ))
    assert not await rbac.check_intent(_intent(READ, SEND))


@pytest.mark.parametrize("role", [None, "", "made_up", "Admin"])
async def test_unknown_role_may_do_nothing(
    rbac: RBACService, facts: Facts, role: str | None
) -> None:
    facts.role = role

    assert not await rbac.check_intent(_intent(READ))
    assert not await rbac.check_action(_call())
    assert await rbac.allowed_tools(user_id=USER, agent_id="legal") == frozenset()


async def test_intent_without_capabilities_is_allowed_without_a_lookup(
    rbac: RBACService, facts: Facts
) -> None:
    assert await rbac.check_intent(_intent())
    assert facts.asked_for == []


async def test_action_is_allowed_when_role_agent_and_flag_allow_it(rbac: RBACService) -> None:
    assert await rbac.check_action(_call())


async def test_action_follows_the_role_and_the_flag_of_the_moment(
    rbac: RBACService, facts: Facts
) -> None:
    assert await rbac.check_action(_call())

    facts.role = "reader"
    assert not await rbac.check_action(_call())

    facts.role = "member"
    facts.flags["messaging_tools"] = False
    assert not await rbac.check_action(_call())


@pytest.mark.parametrize(
    "call",
    [
        _call(tool=None),
        _call(tool="made_up"),
        _call(agent="made_up"),
        _call(tool="library_lookup", action=READ),
        _call(action=READ),
    ],
    ids=["no_tool", "unknown_tool", "unknown_agent", "another_agents_tool", "wrong_action"],
)
async def test_action_is_refused(rbac: RBACService, call: AuthorizationRequestDTO) -> None:
    assert not await rbac.check_action(call)


async def test_tools_of_an_agent(rbac: RBACService, facts: Facts) -> None:
    messaging = {"email", "slack", "email_send", "slack_post"}
    tools = await rbac.allowed_tools(user_id=USER, agent_id="legal")
    assert tools == {"retriever", "case_law_search", "web_research"} | messaging

    facts.flags = {"messaging_tools": False, "legal_web_research": False}
    tools = await rbac.allowed_tools(user_id=USER, agent_id="legal")
    assert tools == {"retriever", "case_law_search"}

    assert await rbac.allowed_tools(user_id=None, agent_id="legal") == frozenset()
    assert await rbac.allowed_tools(user_id=USER, agent_id="made_up") is None


@pytest.mark.parametrize(
    ("role", "allowed"), [("admin", True), ("member", False), ("reader", False), (None, False)]
)
async def test_only_an_admin_manages_settings(
    rbac: RBACService, facts: Facts, role: str | None, allowed: bool
) -> None:
    facts.role = role
    permission = ActionTypeEnum.MANAGE_SETTINGS
    assert await rbac.has_permission(user_id=USER, permission=permission) is allowed
