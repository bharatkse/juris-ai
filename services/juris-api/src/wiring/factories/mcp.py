"""
MCP registry composition.

Builds the MCPServerRegistry from configured server connection
settings. Add a new MCP server by adding one entry here plus its
corresponding settings fields — no other runtime wiring changes.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from adapters.clients.mcp.registry import MCPServerRegistry
from config.mcp_gateway import origin_of
from core.dto.approval import SendRouteDTO
from core.dto.clients.mcp import MCPServerConfig, MCPTransport
from core.enums import EnvironmentEnum

if TYPE_CHECKING:
    from config.settings import Settings
    from wiring.mcp_gateway import McpGateway


def build_send_routes(
    *, registry: MCPServerRegistry, mcp_gateway: McpGateway | None
) -> Callable[[str], SendRouteDTO | None]:
    """
    Where a message to one of our servers goes, for the user who approves it.
    None when it can't go anywhere: no gateway route, and not a local test
    server either.
    """

    def route(server_name: str) -> SendRouteDTO | None:
        if mcp_gateway is not None and (found := mcp_gateway.route(server_name)) is not None:
            return found
        if registry.allows_direct_sends(server_name=server_name):
            return SendRouteDTO(server=server_name, sandbox=True)
        return None

    return route


def build_mcp_registry(
    *, settings: Settings, mcp_gateway: McpGateway | None = None
) -> MCPServerRegistry:
    urls = {
        "rag-server": settings.llm.mcp_rag_server_url,
        # Names must match GMAIL_SERVER_NAME / SLACK_SERVER_NAME in
        # agentic/tools/messaging/. Registered only when configured.
        "gmail": settings.llm.MCP_GMAIL_SERVER_URL,
        "slack": settings.llm.MCP_SLACK_SERVER_URL,
    }
    # Names in MCP_GATEWAY_ROUTES go through the MCP gateway, and their
    # direct URL above is not used; none while the gateway is off.
    direct_origins = (
        settings.mcp_gateway.MCP_DIRECT_SEND_ORIGINS
        if settings.app.ENVIRONMENT in (EnvironmentEnum.DEVELOPMENT, EnvironmentEnum.TESTING)
        else frozenset()
    )
    routed = mcp_gateway.client_factories() if mcp_gateway is not None else {}

    direct = {name: url for name, url in urls.items() if url and name not in routed}

    return MCPServerRegistry(
        servers={
            name: MCPServerConfig(
                name=name,
                transport=MCPTransport.STREAMABLE_HTTP,
                url=url,
            )
            for name, url in direct.items()
        },
        direct_sends={name for name, url in direct.items() if origin_of(url) in direct_origins},
        gateway_clients=routed,
        gateway_ready=mcp_gateway.is_ready if mcp_gateway is not None else (lambda _name: False),
    )
