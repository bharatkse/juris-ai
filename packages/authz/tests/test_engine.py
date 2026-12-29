"""How rules combine, and that whatever is missing or unknown denies."""

from __future__ import annotations

from typing import Any

import pytest
import yaml

from juris_authz import AccessRequest, Decision, Policy, PolicyEngine

USER_RULE = {"id": "user", "effect": "allow", "roles": ["member"], "actions": ["read"]}
TOOL_RULE = {"id": "tool", "effect": "allow", "agents": ["legal"], "tools": ["search"]}


def _engine(*rules: dict[str, Any]) -> PolicyEngine:
    return PolicyEngine(
        Policy.model_validate(
            {
                "schema_version": 1,
                "roles": ["member", "reader"],
                "agents": ["legal", "contract"],
                "actions": ["read", "send"],
                "attributes": {"flag": {"api_only": True}, "office_hours": {"api_only": False}},
                "tools": {"search": {"action": "read"}, "post": {"action": "send"}},
                "rules": list(rules),
            }
        )
    )


def _ask(engine: PolicyEngine, *, api_only: bool = True, **changes: Any) -> Decision:
    fields: dict[str, Any] = {
        "role": "member",
        "action": "read",
        "agent": "legal",
        "tool": "search",
        **changes,
    }
    return engine.decide(AccessRequest(**fields), evaluates_api_only=api_only)


def test_a_tool_call_needs_the_role_and_the_agent() -> None:
    assert _ask(_engine(USER_RULE, TOOL_RULE)) == Decision(True, "allowed", "tool")
    assert _ask(_engine(USER_RULE)).reason == "no_matching_rule"
    assert _ask(_engine(TOOL_RULE)).reason == "no_matching_rule"


@pytest.mark.parametrize(
    "changes, reason",
    [
        ({"role": "root"}, "unknown_role"),
        ({"role": None}, "unknown_role"),
        ({"role": ["member"]}, "unknown_role"),
        ({"action": "delete"}, "unknown_action"),
        ({"agent": "other"}, "unknown_agent"),
        ({"agent": None}, "unknown_agent"),
        ({"tool": "other"}, "unknown_tool"),
        ({"tool": None}, "unknown_tool"),
        ({"action": "send"}, "wrong_action_for_tool"),
        ({"attributes": {"typo": True}}, "unknown_attribute"),
    ],
)
def test_an_unknown_value_denies(changes: dict[str, Any], reason: str) -> None:
    assert _ask(_engine(USER_RULE, TOOL_RULE), **changes) == Decision(False, reason)


@pytest.mark.parametrize("order", [1, -1])
def test_a_deny_rule_wins_in_any_order(order: int) -> None:
    deny = {"id": "no", "effect": "deny", "roles": ["member"], "actions": ["read"]}

    decision = _ask(_engine(*[USER_RULE, TOOL_RULE, deny][::order]))

    assert decision == Decision(False, "denied_by_rule", "no")


def test_a_deny_rule_for_other_roles_does_not_apply() -> None:
    deny = {**TOOL_RULE, "id": "no", "effect": "deny", "roles": ["reader"]}

    assert _ask(_engine(USER_RULE, TOOL_RULE, deny)).allowed


@pytest.mark.parametrize("effect", ["allow", "deny"])
@pytest.mark.parametrize("attribute", ["flag", "office_hours"])
@pytest.mark.parametrize("given", [{}, None, "true", 1])
def test_a_missing_or_unusable_attribute_denies(effect: str, attribute: str, given: Any) -> None:
    """Even when another rule allows the call without any condition."""

    rule = {**TOOL_RULE, "id": "conditional", "effect": effect, "when": {attribute: True}}
    attributes = {} if given == {} else {attribute: given}

    decision = _ask(_engine(USER_RULE, TOOL_RULE, rule), attributes=attributes)

    assert decision == Decision(False, "missing_attribute", "conditional")


@pytest.mark.parametrize("value", [True, False])
def test_a_condition_decides_whether_a_rule_applies(value: bool) -> None:
    allow = {**TOOL_RULE, "when": {"office_hours": True}}
    deny = {**TOOL_RULE, "id": "no", "effect": "deny", "when": {"office_hours": False}}
    attributes = {"office_hours": value}

    assert _ask(_engine(USER_RULE, allow), attributes=attributes).allowed is value
    assert _ask(_engine(USER_RULE, TOOL_RULE, deny), attributes=attributes).allowed is value


class TestWithoutApiOnlyAttributes:
    """As the gateway asks."""

    def test_an_allow_rule_still_allows_and_says_what_was_skipped(self) -> None:
        engine = _engine(USER_RULE, {**TOOL_RULE, "when": {"flag": True}})

        assert _ask(engine, api_only=False) == Decision(True, "allowed", "tool", ("flag",))

    def test_a_deny_rule_does_not_deny_and_says_what_was_skipped(self) -> None:
        deny = {**TOOL_RULE, "id": "no", "effect": "deny", "when": {"flag": True}}

        decision = _ask(_engine(USER_RULE, TOOL_RULE, deny), api_only=False)

        assert decision == Decision(True, "allowed", "tool", ("flag",))

    @pytest.mark.parametrize("effect", ["allow", "deny"])
    def test_any_other_missing_attribute_still_denies(self, effect: str) -> None:
        rule = {
            **TOOL_RULE,
            "id": "both",
            "effect": effect,
            "when": {"flag": True, "office_hours": True},
        }

        decision = _ask(_engine(USER_RULE, TOOL_RULE, rule), api_only=False)

        assert decision == Decision(False, "missing_attribute", "both")

    def test_a_condition_known_to_be_false_is_not_reported_as_skipped(self) -> None:
        rule = {**TOOL_RULE, "id": "both", "when": {"flag": True, "office_hours": True}}

        decision = _ask(
            _engine(USER_RULE, TOOL_RULE, rule),
            api_only=False,
            attributes={"office_hours": False},
        )

        assert decision == Decision(True, "allowed", "tool")


def test_the_policy_is_plain_yaml_values() -> None:
    """model_dump() is what the version hashes, so it must round-trip."""

    policy = _engine(USER_RULE, TOOL_RULE).policy

    assert Policy.model_validate(yaml.safe_load(yaml.safe_dump(policy.model_dump(mode="json"))))
