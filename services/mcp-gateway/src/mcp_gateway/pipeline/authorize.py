"""
Step 2: may this user run this tool.

Until approvals are enforced here (Phase 4), a write runs only on a sandbox
server. A sandbox server is never used in production.
"""

from __future__ import annotations

from dataclasses import dataclass

from mcp_gateway.config import Environment
from mcp_gateway.pipeline.context import Principal
from mcp_gateway.registry.models import ServerEntry, ToolAccess, ToolEntry


@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    reason: str


class Authorizer:
    def __init__(self, *, environment: Environment) -> None:
        self._environment = environment

    def authorize(self, *, principal: Principal, server: ServerEntry, tool: ToolEntry) -> Decision:
        if not principal.user_id:
            return Decision(allowed=False, reason="no_user")
        if server.sandbox and self._environment is Environment.PRODUCTION:
            return Decision(allowed=False, reason="sandbox_in_production")
        if tool.access is not ToolAccess.READ and not server.sandbox:
            return Decision(allowed=False, reason="write_outside_sandbox")
        return Decision(allowed=True, reason="allowed")
