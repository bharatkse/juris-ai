"""
MCP server registry.

The MCP servers the application may call, all behind the MCP gateway
(services/mcp-gateway), which checks approvals and records every call. There
is no direct connection to any other server.

One connection per call: call_tool() connects, invokes and disconnects.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping

from adapters.clients.mcp.base import MCPClient
from adapters.observability.logger import get_logger
from core.dto.clients.mcp import ApprovedSender, MCPCallOutcome, MCPToolCallResult
from core.enums import NotSentReasonEnum
from core.exceptions.mcp import MCPToolCallError

log = get_logger(__name__)


class MCPServerRegistry:
    """
    Registry of the MCP servers behind the gateway.
    """

    def __init__(
        self,
        *,
        gateway_clients: Mapping[str, Callable[[], MCPClient]] | None = None,
        gateway_ready: Callable[[str], bool] = lambda _name: False,
    ) -> None:
        """
        gateway_clients builds the client of each server with a route through
        the MCP gateway. gateway_ready says whether it may be used right now
        (wiring/mcp_gateway.py); until then its calls are refused.
        """

        self._gateway_clients = dict(gateway_clients or {})
        self._gateway_ready = gateway_ready

        log.info(
            "Initialized MCP server registry with %d server(s): %s.",
            len(self._gateway_clients),
            ", ".join(self._gateway_clients),
        )

    def client_for(self, *, server_name: str) -> MCPClient:
        """
        Build a new (unconnected) client for the given server.

        Callers should use this as an async context manager:

            async with registry.client_for(server_name="gmail") as client:
                tools = await client.list_tools()
        """

        gateway_client = self._gateway_clients.get(server_name)
        if gateway_client is None:
            log.warning(
                "Refused a call to MCP server '%s': it has no route through the MCP gateway.",
                server_name,
            )
            raise MCPToolCallError(
                f"MCP server '{server_name}' has no route through the MCP gateway.",
                outcome=MCPCallOutcome.NOT_SENT,
                reason=NotSentReasonEnum.DIRECT_SEND_REFUSED,
            )
        if not self._gateway_ready(server_name):
            raise MCPToolCallError(
                f"MCP server '{server_name}' is unavailable: the MCP gateway has not "
                "confirmed it.",
                outcome=MCPCallOutcome.NOT_SENT,
            )
        return gateway_client()

    async def call_tool(
        self,
        *,
        server_name: str,
        tool_name: str,
        arguments: dict[str, object],
        approval_id: str | None = None,
        sender: ApprovedSender | None = None,
    ) -> MCPToolCallResult:
        """
        One call: connect, invoke, disconnect. approval_id: of the user's
        approval, for a call that sends something; sender: the user's own
        account it names, if any.
        """

        async with self.client_for(server_name=server_name) as client:
            return await client.call_tool(
                name=tool_name, arguments=arguments, approval_id=approval_id, sender=sender
            )

    def is_available(self, *, server_name: str) -> bool:
        """Whether it has a route that the gateway has confirmed."""

        return server_name in self._gateway_clients and self._gateway_ready(server_name)
