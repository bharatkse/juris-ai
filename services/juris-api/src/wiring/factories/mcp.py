"""
MCP registry composition.

Every MCP server the application calls goes through the MCP gateway
(MCP_GATEWAY_ROUTES, config/mcp_gateway.py). Without the gateway there are
none.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from adapters.clients.mcp.registry import MCPServerRegistry
from core.dto.approval import SendRouteDTO

if TYPE_CHECKING:
    from wiring.mcp_gateway import McpGateway


def build_send_routes(*, mcp_gateway: McpGateway | None) -> Callable[[str], SendRouteDTO | None]:
    """
    Where a message to one of our servers goes, for the user who approves it.
    None when it can't go anywhere: no gateway, or no route.
    """

    def route(server_name: str) -> SendRouteDTO | None:
        return mcp_gateway.route(server_name) if mcp_gateway is not None else None

    return route


def build_mcp_registry(*, mcp_gateway: McpGateway | None = None) -> MCPServerRegistry:
    if mcp_gateway is None:
        return MCPServerRegistry()

    return MCPServerRegistry(
        gateway_clients=mcp_gateway.client_factories(),
        gateway_ready=mcp_gateway.is_ready,
    )
