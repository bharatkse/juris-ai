"""
Decides requests against a Policy. No I/O, no LLM, no state.

Denied unless every part of the request is known and a rule allows it. For a
tool call two rules must allow it: one lets the user's role take the tool's
action, one lets the agent use the tool. A deny rule that applies always wins.

A condition needs its attribute. If the caller doesn't give it, or gives
something other than True or False, the request is denied, whatever other
rules say. The one exception is an ``api_only`` attribute when the caller says
it can't evaluate those (the MCP gateway): the condition then neither allows
nor denies, and the Decision names it in ``unevaluated``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from juris_authz.models import Effect, Policy, Rule


@dataclass(frozen=True, slots=True)
class AccessRequest:
    """``agent`` and ``tool`` are given together, for a tool call, or not at all."""

    role: str | None
    action: str
    agent: str | None = None
    tool: str | None = None
    attributes: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    # For logs: never names a value the caller sent.
    reason: str
    # The rule that decided, or None when none matched.
    rule_id: str | None = None
    # api_only attributes the decision would have depended on.
    unevaluated: tuple[str, ...] = ()


class PolicyEngine:
    def __init__(self, policy: Policy) -> None:
        self.policy = policy

    def decide(self, request: AccessRequest, *, evaluates_api_only: bool = True) -> Decision:
        if (refusal := self._unknown(request)) is not None:
            return Decision(allowed=False, reason=refusal)

        rules = [rule for rule in self.policy.rules if _applies(rule, request)]
        # Deny rules first, so that one that applies is what gets reported.
        rules.sort(key=lambda rule: rule.effect is Effect.ALLOW)

        allowed_by: dict[bool, str] = {}
        unevaluated: set[str] = set()
        for rule in rules:
            holds = True
            skipped: set[str] = set()
            for name, wanted in rule.when.items():
                if self.policy.attributes[name].api_only and not evaluates_api_only:
                    skipped.add(name)
                    continue
                value = request.attributes.get(name)
                if not isinstance(value, bool):
                    return Decision(allowed=False, reason="missing_attribute", rule_id=rule.id)
                holds = holds and value is wanted
            if not holds:
                continue

            unevaluated |= skipped
            if rule.effect is Effect.ALLOW:
                allowed_by.setdefault(rule.about_tools, rule.id)
            elif not skipped:
                return Decision(allowed=False, reason="denied_by_rule", rule_id=rule.id)

        needed = [False] if request.tool is None else [False, True]
        if any(kind not in allowed_by for kind in needed):
            return Decision(
                allowed=False, reason="no_matching_rule", unevaluated=tuple(sorted(unevaluated))
            )
        return Decision(
            allowed=True,
            reason="allowed",
            rule_id=allowed_by[needed[-1]],
            unevaluated=tuple(sorted(unevaluated)),
        )

    def _unknown(self, request: AccessRequest) -> str | None:
        policy = self.policy
        if request.role not in policy.roles:
            return "unknown_role"
        if request.action not in policy.actions:
            return "unknown_action"
        if any(name not in policy.attributes for name in request.attributes):
            return "unknown_attribute"
        if request.agent is None and request.tool is None:
            return None
        if request.agent not in policy.agents:
            return "unknown_agent"
        if request.tool is None or request.tool not in policy.tools:
            return "unknown_tool"
        if policy.tools[request.tool].action != request.action:
            return "wrong_action_for_tool"
        return None

    def allowed_actions(
        self, *, role: str | None, attributes: Mapping[str, object]
    ) -> frozenset[str]:
        """The actions the role may take."""

        return frozenset(
            action
            for action in self.policy.actions
            if self.decide(AccessRequest(role=role, action=action, attributes=attributes)).allowed
        )

    def allowed_tools(
        self, *, role: str | None, agent: str, attributes: Mapping[str, object]
    ) -> frozenset[str]:
        """The tools the agent may use for a user with this role."""

        return frozenset(
            name
            for name, tool in self.policy.tools.items()
            if self.decide(
                AccessRequest(
                    role=role, action=tool.action, agent=agent, tool=name, attributes=attributes
                )
            ).allowed
        )


def _applies(rule: Rule, request: AccessRequest) -> bool:
    if rule.roles and request.role not in rule.roles:
        return False
    if rule.about_tools:
        return request.agent in rule.agents and request.tool in rule.tools
    return request.action in rule.actions
