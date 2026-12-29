"""
MCP server registry.

Resolves the configured MCP client for a given server name. Mirrors
the shape of clients/resolver.py (LLMResolver) intentionally — same
resolution pattern, different core.

Sessions are connect-per-call by default: each call_tool() acquires a
fresh connection via an async context manager and releases it
immediately after. This keeps Execution State simple (no long-lived
session to track per request) at the cost of reconnect overhead per
call. Revisit with a pooled/long-lived session if that overhead proves
significant under load.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping

from adapters.clients.mcp.base import MCPClient
from adapters.clients.mcp.client import MCPClientImpl
from adapters.observability.logger import get_logger
from core.dto.clients.mcp import MCPCallOutcome, MCPServerConfig, MCPToolCallResult
from core.exceptions.mcp import MCPServerNotConfiguredError, MCPToolCallError

log = get_logger(__name__)


class MCPServerRegistry:
    """
    Registry of configured MCP servers.
    """

    def __init__(
        self,
        *,
        servers: dict[str, MCPServerConfig],
        gateway_clients: Mapping[str, Callable[[], MCPClient]] | None = None,
        gateway_ready: Callable[[str], bool] = lambda _name: False,
    ) -> None:
        """
        servers are called directly. gateway_clients builds the client of
        each server that goes through the MCP gateway instead; a name is in
        one or the other, never both, so a routed call has no direct path to
        fall back to. gateway_ready says whether a routed server may be
        used right now (wiring/mcp_gateway.py); until then its calls are
        refused.
        """

        self._servers = servers
        self._gateway_clients = dict(gateway_clients or {})
        self._gateway_ready = gateway_ready

        if both := sorted(set(servers) & set(self._gateway_clients)):
            raise ValueError(f"MCP servers both direct and routed: {', '.join(both)}.")

        log.info(
            "Initialized MCP server registry with %d server(s): %s.",
            len(servers),
            ", ".join(servers.keys()),
        )

    def get_config(self, *, server_name: str) -> MCPServerConfig:
        try:
            return self._servers[server_name]

        except KeyError as exc:
            log.exception("MCP server '%s' is not configured.", server_name)

            raise MCPServerNotConfiguredError(
                message=f"MCP server '{server_name}' is not configured."
            ) from exc

    def client_for(self, *, server_name: str) -> MCPClient:
        """
        Build a new (unconnected) client for the given server.

        Callers should use this as an async context manager:

            async with registry.client_for(server_name="rag-server") as client:
                result = await client.call_tool(name="retrieve", arguments={...})
        """

        if (gateway_client := self._gateway_clients.get(server_name)) is not None:
            if not self._gateway_ready(server_name):
                raise MCPToolCallError(
                    f"MCP server '{server_name}' is unavailable: the MCP gateway has not "
                    "confirmed it.",
                    outcome=MCPCallOutcome.NOT_SENT,
                )
            return gateway_client()

        config = self.get_config(server_name=server_name)

        return MCPClientImpl(config=config)

    async def call_tool(
        self,
        *,
        server_name: str,
        tool_name: str,
        arguments: dict[str, object],
    ) -> MCPToolCallResult:
        """
        Convenience one-shot call: connect, invoke, disconnect.
        """

        async with self.client_for(server_name=server_name) as client:
            return await client.call_tool(name=tool_name, arguments=arguments)

    def is_available(self, *, server_name: str) -> bool:
        """False only for a routed server the gateway has not confirmed (yet)."""

        return server_name not in self._gateway_clients or self._gateway_ready(server_name)

    def supports(self, *, server_name: str) -> bool:
        return server_name in self._servers or server_name in self._gateway_clients
