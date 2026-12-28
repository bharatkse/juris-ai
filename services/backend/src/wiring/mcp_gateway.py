"""
The application's side of the MCP gateway (services/mcp-gateway): the token
issuer, the clients of routed servers, and whether each may be used yet.

A route is used only once the gateway has said what is behind it: its registry
alone knows which servers are sandboxes, and one must never be used in
production. Until then, and whenever the gateway can't be asked, the route is
unavailable and its calls are refused; nothing else depends on it. A mistake
in our own settings still stops the start (config/mcp_gateway.py).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import suppress
from enum import StrEnum
from functools import partial
from typing import TYPE_CHECKING

import httpx2

from adapters.clients.mcp.base import MCPClient
from adapters.clients.mcp.gateway_client import GatewayMCPClient, ReadToolNames
from adapters.observability.logger import get_logger
from adapters.security.gateway_token import GatewayTokenIssuer
from config.mcp_gateway import MCPGatewaySettings, load_signing_key
from core.enums import EnvironmentEnum

if TYPE_CHECKING:
    from config.settings import Settings

log = get_logger(__name__)

_CHECK_TIMEOUT_S = 3.0
# How soon a gateway that came up, or went down, is noticed.
_CHECK_INTERVAL_S = 15.0


class RouteState(StrEnum):
    READY = "ready"
    # The gateway is down, or doesn't know the server. Checked again.
    UNAVAILABLE = "unavailable"
    # A sandbox server in production.
    REFUSED = "refused"


_LOG_LEVEL_AND_TEXT = {
    RouteState.READY: (logging.INFO, "MCP gateway confirmed the server for '%s'."),
    RouteState.UNAVAILABLE: (
        logging.WARNING,
        "MCP gateway can't confirm the server for '%s'; its tools are unavailable.",
    ),
    RouteState.REFUSED: (
        logging.ERROR,
        "MCP gateway route '%s' leads to a sandbox server, never used in production.",
    ),
}


class McpGateway:
    """Process-lifetime. start() and stop() belong to the app's lifespan."""

    def __init__(
        self,
        *,
        settings: MCPGatewaySettings,
        tokens: GatewayTokenIssuer,
        production: bool,
        check_interval_s: float,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self.tokens = tokens
        self._base_url = (settings.MCP_GATEWAY_URL or "").rstrip("/")
        self._timeout_s = settings.MCP_GATEWAY_TIMEOUT_S
        # Our name for a server -> the gateway's.
        self._routes = dict(settings.MCP_GATEWAY_ROUTES)
        self._states = dict.fromkeys(self._routes, RouteState.UNAVAILABLE)
        self._production = production
        self._transport = transport
        self._check_interval_s = check_interval_s
        self._checking: asyncio.Task[None] | None = None

    async def start(self) -> None:
        """
        Check every route once, then keep checking in the background. Raises
        only for a confirmed sandbox server in production.
        """

        log.info(
            "MCP gateway on: %s.",
            ", ".join(f"{name} -> {target}" for name, target in sorted(self._routes.items())),
            extra={"operation": "mcp_gateway_routes", "routes": dict(self._routes)},
        )
        await self.check()

        if refused := sorted(n for n, s in self._states.items() if s is RouteState.REFUSED):
            raise RuntimeError(
                "MCP_GATEWAY_ROUTES leads to a sandbox server for: "
                f"{', '.join(refused)}; refusing to start in production."
            )
        self._checking = asyncio.create_task(self._keep_checking())

    async def stop(self) -> None:
        if self._checking is not None:
            self._checking.cancel()
            with suppress(asyncio.CancelledError):
                await self._checking

    def is_ready(self, name: str) -> bool:
        return self._states.get(name) is RouteState.READY

    def status(self) -> dict[str, str]:
        return {name: state.value for name, state in sorted(self._states.items())}

    def client_factories(self) -> dict[str, Callable[[], MCPClient]]:
        """A client factory per routed server name."""

        return {
            name: partial(
                GatewayMCPClient,
                server_name=name,
                url=f"{self._base_url}/servers/{target}/mcp",
                tokens=self.tokens,
                timeout_s=self._timeout_s,
                read_tools=ReadToolNames(),
            )
            for name, target in self._routes.items()
        }

    async def check(self) -> None:
        """Ask the gateway about every route. Never raises."""

        async with httpx2.AsyncClient(
            transport=self._transport,
            timeout=_CHECK_TIMEOUT_S,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            states = await asyncio.gather(
                *(self._state_of(client, target) for target in self._routes.values())
            )
        for name, state in zip(self._routes, states, strict=True):
            if state is not self._states[name] or self._checking is None:
                log.log(
                    *_LOG_LEVEL_AND_TEXT[state],
                    name,
                    extra={"operation": "mcp_gateway_check", "mcp_server": name, "state": state},
                )
            self._states[name] = state

    async def _state_of(self, client: httpx2.AsyncClient, target: str) -> RouteState:
        """From the server's public metadata document."""

        try:
            async with asyncio.timeout(_CHECK_TIMEOUT_S):
                response = await client.get(
                    f"{self._base_url}/.well-known/oauth-protected-resource/servers/{target}/mcp"
                )
            response.raise_for_status()
            sandbox = response.json().get("juris_sandbox")
        except Exception:
            return RouteState.UNAVAILABLE

        if not isinstance(sandbox, bool):
            return RouteState.UNAVAILABLE
        return RouteState.REFUSED if sandbox and self._production else RouteState.READY

    async def _keep_checking(self) -> None:
        while True:
            await asyncio.sleep(self._check_interval_s)
            await self.check()


def build_mcp_gateway(*, settings: Settings) -> McpGateway | None:
    """None while the gateway is off."""

    gateway = settings.mcp_gateway
    if not gateway.MCP_GATEWAY_ENABLED or gateway.MCP_GATEWAY_SIGNING_KEY is None:
        return None

    secondary = gateway.MCP_GATEWAY_SECONDARY_KEY
    return McpGateway(
        settings=gateway,
        tokens=GatewayTokenIssuer(
            signing_key=load_signing_key(gateway.MCP_GATEWAY_SIGNING_KEY),
            secondary_key=load_signing_key(secondary) if secondary is not None else None,
            issuer=gateway.MCP_GATEWAY_TOKEN_ISSUER,
            ttl_s=gateway.MCP_GATEWAY_TOKEN_TTL_S,
        ),
        production=settings.app.ENVIRONMENT is EnvironmentEnum.PRODUCTION,
        check_interval_s=_CHECK_INTERVAL_S,
    )
