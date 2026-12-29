"""
Runs the steps in order and logs one line per call, refused ones included.

Order: authenticate (HTTP layer) -> authorize -> proxy.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from mcp.types import CallToolResult, ListToolsResult

from mcp_gateway.errors import GatewayError, NotAuthorizedError
from mcp_gateway.pipeline.authorize import Authorizer
from mcp_gateway.pipeline.context import Principal
from mcp_gateway.pipeline.proxy import Proxy
from mcp_gateway.registry.loader import ServerRegistry

logger = logging.getLogger(__name__)

# In ``_meta`` of a listed tool: "read" or "write", from our registry.
ACCESS_META_KEY = "juris-ai/access"


class PipelineRunner:
    def __init__(self, *, registry: ServerRegistry, authorizer: Authorizer, proxy: Proxy) -> None:
        self._registry = registry
        self._authorizer = authorizer
        self._proxy = proxy

    async def list_tools(self, *, principal: Principal, server: str) -> ListToolsResult:
        """
        Only tools this user could call now: authorized and not quarantined.
        Each says whether we count it as a read or a write, so a caller that
        loses its connection to us knows if the call may have changed anything.
        """

        entry = self._registry.server(server)
        verified = await self._proxy.tools(entry)
        return ListToolsResult(
            tools=[
                verified[tool.name].model_copy(
                    update={"meta": {ACCESS_META_KEY: tool.access.value}}
                )
                for tool in entry.tools
                if tool.name in verified
                and self._authorizer.authorize(principal=principal, server=entry, tool=tool).allowed
            ]
        )

    async def call_tool(
        self, *, principal: Principal, server: str, tool: str, arguments: dict[str, Any]
    ) -> CallToolResult:
        started = time.perf_counter()
        # Names are logged only once found in the registry: until then they
        # are whatever the caller typed.
        fields: dict[str, Any] = {
            "user_id": principal.user_id,
            "role": principal.role,
            "agent": principal.agent,
            "token_id": principal.token_id,
            "server": None,
            "tool": None,
            "verdict": "error",
            "reason": "internal_error",
            # Absent on success and when we crashed (nobody can say).
            "outcome": None,
            # The policy rule that decided, and the conditions it has that
            # only the API can check.
            "rule": None,
            "not_evaluated": [],
        }

        try:
            server_entry = self._registry.server(server)
            fields["server"] = server_entry.name
            tool_entry = self._registry.tool(server, tool)
            fields["tool"] = tool_entry.name

            decision = self._authorizer.authorize(
                principal=principal, server=server_entry, tool=tool_entry
            )
            fields.update(rule=decision.rule_id, not_evaluated=list(decision.unevaluated))
            if not decision.allowed:
                fields.update(verdict="denied", reason=decision.reason)
                raise NotAuthorizedError

            result = await self._proxy.call(
                server=server_entry, tool=tool_entry, arguments=arguments
            )
            fields.update(verdict="allowed", reason="tool_error" if result.is_error else "ok")
            return result

        except NotAuthorizedError as exc:
            fields["outcome"] = exc.outcome.value
            raise
        except GatewayError as exc:
            fields["outcome"] = exc.outcome.value
            fields.update(verdict=_VERDICTS.get(exc.reason, "error"), reason=exc.reason)
            raise
        finally:
            fields["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
            logger.info("mcp_tool_call", extra={"fields": fields})


_VERDICTS = {
    "unknown_server": "denied",
    "unknown_tool": "denied",
    "tool_quarantined": "denied",
    "outcome_unknown": "outcome_unknown",
}
