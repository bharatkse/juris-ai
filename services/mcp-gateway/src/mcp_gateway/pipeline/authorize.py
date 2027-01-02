"""
Step 2: may this agent run this tool for this user.

The access policy (packages/authz) decides from the token's signed role and
agent. Two rules of the gateway itself come first: a sandbox server is never
used in production, and a write runs on another server only if this
environment's settings name it (MCP_GATEWAY_ENABLED_SERVERS).
"""

from __future__ import annotations

from juris_authz import AccessRequest, Decision, PolicyEngine

from mcp_gateway.config import Environment
from mcp_gateway.pipeline.context import Principal
from mcp_gateway.registry.loader import ServerRegistry
from mcp_gateway.registry.models import ServerEntry, ToolAccess, ToolEntry


class Authorizer:
    def __init__(
        self,
        *,
        environment: Environment,
        engine: PolicyEngine,
        enabled_servers: frozenset[str] = frozenset(),
    ) -> None:
        self._enabled_servers = enabled_servers
        self._environment = environment
        self._engine = engine

    def authorize(self, *, principal: Principal, server: ServerEntry, tool: ToolEntry) -> Decision:
        if server.sandbox and self._environment is Environment.PRODUCTION:
            return Decision(allowed=False, reason="sandbox_in_production")
        if (
            tool.access is not ToolAccess.READ
            and not server.sandbox
            and server.name not in self._enabled_servers
        ):
            return Decision(allowed=False, reason="server_not_enabled")

        name = self._engine.policy.mcp_tools.get((server.name, tool.name))
        if name is None:
            return Decision(allowed=False, reason="tool_not_in_policy")
        return self._engine.decide(
            AccessRequest(
                role=principal.role,
                action=self._engine.policy.tools[name].action,
                agent=principal.agent,
                tool=name,
            ),
            # Feature flags: only the API knows them, and it has decided.
            evaluates_api_only=False,
        )


def assert_registry_matches_policy(*, registry: ServerRegistry, engine: PolicyEngine) -> None:
    """
    Both files name the tools behind this gateway, and say whether each
    writes. ValueError if they disagree: a tool nobody could call, or a write
    the policy treats as a read, is a mistake to fix before starting.
    """

    policy = engine.policy
    registered = {
        (server.name, tool.name): tool for server in registry.servers() for tool in server.tools
    }
    problems = [
        f"{server}/{tool} is only in {where}"
        for only, where in (
            (registered.keys() - policy.mcp_tools.keys(), "the registry"),
            (policy.mcp_tools.keys() - registered.keys(), "the access policy"),
        )
        for server, tool in only
    ]
    for key, tool in registered.items():
        if key not in policy.mcp_tools:
            continue
        reads = policy.tools[policy.mcp_tools[key]].action == ToolAccess.READ.value
        if reads is not (tool.access is ToolAccess.READ):
            problems.append(f"{'/'.join(key)} reads in one and writes in the other")
    if problems:
        raise ValueError(
            f"The registry and the access policy disagree: {'; '.join(sorted(problems))}."
        )
