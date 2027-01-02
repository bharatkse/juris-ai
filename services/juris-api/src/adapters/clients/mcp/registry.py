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

from collections.abc import Callable, Collection, Mapping

from adapters.clients.mcp.base import MCPClient
from adapters.clients.mcp.client import MCPClientImpl
from adapters.observability.logger import get_logger
from core.dto.clients.mcp import (
    ApprovedSender,
    MCPCallOutcome,
    MCPServerConfig,
    MCPToolCallResult,
)
from core.enums import NotSentReasonEnum
from core.exceptions.mcp import MCPServerNotConfiguredError, MCPToolCallError

log = get_logger(__name__)

# What a server may be asked directly without an approval. Everything else
# counts as a send.
_DIRECT_READS = frozenset({("gmail", "search_messages"), ("slack", "conversations_history")})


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
        direct_sends: Collection[str] = (),
    ) -> None:
        """
        servers are called directly. gateway_clients builds the client of
        each server that goes through the MCP gateway instead; a name is in
        one or the other, never both, so a routed call has no direct path to
        fall back to. gateway_ready says whether a routed server may be
        used right now (wiring/mcp_gateway.py); until then its calls are
        refused.

        direct_sends names the servers that may be sent to without the
        gateway, which checks approvals and records calls: local test servers
        in development, none elsewhere (wiring/factories/mcp.py).
        """

        self._servers = servers
        self._gateway_clients = dict(gateway_clients or {})
        self._gateway_ready = gateway_ready
        self._direct_sends = frozenset(direct_sends)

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
        approval_id: str | None = None,
        sender: ApprovedSender | None = None,
    ) -> MCPToolCallResult:
        """
        One call: connect, invoke, disconnect. approval_id: of the user's
        approval, for a call that sends something; sender: the user's own
        account it names, if any.
        """

        if (
            server_name not in self._gateway_clients
            and server_name not in self._direct_sends
            and (server_name, tool_name) not in _DIRECT_READS
        ):
            log.warning(
                "Refused a send to MCP server '%s': it does not go through the MCP gateway.",
                server_name,
            )
            raise MCPToolCallError(
                f"MCP server '{server_name}' may not be sent to directly.",
                outcome=MCPCallOutcome.NOT_SENT,
                reason=NotSentReasonEnum.DIRECT_SEND_REFUSED,
            )

        async with self.client_for(server_name=server_name) as client:
            return await client.call_tool(
                name=tool_name, arguments=arguments, approval_id=approval_id, sender=sender
            )

    def is_available(self, *, server_name: str) -> bool:
        """False only for a routed server the gateway has not confirmed (yet)."""

        return server_name not in self._gateway_clients or self._gateway_ready(server_name)

    def allows_direct_sends(self, *, server_name: str) -> bool:
        return server_name in self._direct_sends

    def supports(self, *, server_name: str) -> bool:
        return server_name in self._servers or server_name in self._gateway_clients
