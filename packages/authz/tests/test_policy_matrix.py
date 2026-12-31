"""
policy.yaml, for every role, agent, tool and flag. EXPECTED is written out
here, not derived from the policy, so a change to who may do what has to be
made in both places.
"""

from __future__ import annotations

from itertools import product

import pytest

from juris_authz import AccessRequest, PolicyEngine, load_policy

ENGINE = PolicyEngine(load_policy())

RESEARCH = {"read", "analyze", "generate"}
ROLE_ACTIONS = {
    "reader": RESEARCH,
    "member": RESEARCH | {"send"},
    "admin": RESEARCH | {"send", "manage_settings", "read_audit", "manage_sends"},
    "no-such-role": set(),
    None: set(),
}
SENDS = {"email_send", "slack_post"}
MESSAGING = {"email", "slack"} | SENDS
ALWAYS = {
    "legal": {"retriever", "case_law_search"},
    "contract": {"retriever", "library_lookup"},
    "no-such-agent": set(),
}
TOOLS = {"retriever", "library_lookup", "case_law_search", "web_research", *MESSAGING}


def _expected(role: str | None, agent: str, tool: str, messaging: bool, web: bool) -> bool:
    tools = set(ALWAYS[agent])
    if messaging and agent in ("legal", "contract"):
        tools |= MESSAGING
    if web and agent == "legal":
        tools.add("web_research")
    return tool in tools and ("send" if tool in SENDS else "read") in ROLE_ACTIONS[role]


def test_the_policy_names_exactly_these() -> None:
    policy = ENGINE.policy

    assert set(policy.tools) == TOOLS
    assert set(policy.roles) == {"reader", "member", "admin"}
    assert set(policy.agents) == {"legal", "contract"}
    assert {name for name, tool in policy.tools.items() if tool.action == "send"} == SENDS


@pytest.mark.parametrize("role", ROLE_ACTIONS)
def test_what_each_role_may_do(role: str | None) -> None:
    allowed = {
        action
        for action in ENGINE.policy.actions
        if ENGINE.decide(AccessRequest(role=role, action=action)).allowed
    }

    assert allowed == ROLE_ACTIONS[role]


@pytest.mark.parametrize("messaging, web", product([False, True], repeat=2))
@pytest.mark.parametrize("agent", ALWAYS)
@pytest.mark.parametrize("role", ROLE_ACTIONS)
def test_every_tool(role: str | None, agent: str, messaging: bool, web: bool) -> None:
    flags = {"messaging_tools": messaging, "legal_web_research": web}

    for tool, action in product([*sorted(TOOLS), "parser"], ENGINE.policy.actions):
        decision = ENGINE.decide(
            AccessRequest(role=role, action=action, agent=agent, tool=tool, attributes=flags)
        )
        right_action = action == ("send" if tool in SENDS else "read")
        assert decision.allowed is (
            tool in TOOLS and right_action and _expected(role, agent, tool, messaging, web)
        ), (tool, action)

    assert ENGINE.allowed_tools(role=role, agent=agent, attributes=flags) == {
        tool for tool in TOOLS if _expected(role, agent, tool, messaging, web)
    }


@pytest.mark.parametrize("role, agent, tool", product(ROLE_ACTIONS, ALWAYS, sorted(TOOLS)))
def test_a_caller_that_cannot_evaluate_flags_only_adds_what_depends_on_them(
    role: str | None, agent: str, tool: str
) -> None:
    """The gateway against the API, for every combination of the flags."""

    request = AccessRequest(
        role=role, action=ENGINE.policy.tools[tool].action, agent=agent, tool=tool
    )
    gateway = ENGINE.decide(request, evaluates_api_only=False)
    api = [_expected(role, agent, tool, *flags) for flags in product([False, True], repeat=2)]

    # Everything the API allows under any flags, and nothing else.
    assert gateway.allowed is any(api)
    # An extra call (the API refuses it under some flags) names the reason.
    if gateway.allowed and not all(api):
        assert gateway.unevaluated == (
            ("legal_web_research",) if tool == "web_research" else ("messaging_tools",)
        )
    if gateway.allowed and all(api):
        assert gateway.unevaluated == ()
