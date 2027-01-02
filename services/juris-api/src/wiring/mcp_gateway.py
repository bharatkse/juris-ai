"""
The application's side of the MCP gateway (services/mcp-gateway): the token
issuer, the clients of routed servers, and whether each may be used yet.

A route is used only once the gateway has said what is behind it: its registry
alone knows which servers are sandboxes, and one must never be used in
production. Until then, and whenever the gateway can't be asked, the route is
unavailable and its calls are refused; nothing else depends on it. The same
holds while the gateway has another version of the access policy
(packages/authz), whose calls it would refuse. A mistake
in our own settings still stops the start (config/mcp_gateway.py).

The same check reads the state of the gateway's audit and how long it keeps
what calls carried.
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
from adapters.clients.mcp.gateway_audit import GatewayAuditClient
from adapters.clients.mcp.gateway_client import GatewayMCPClient, ReadToolNames
from adapters.clients.mcp.gateway_connections import GatewayConnectionsClient
from adapters.clients.mcp.gateway_switches import GatewaySwitchesClient
from adapters.observability.logger import get_logger
from adapters.observability.metrics import metrics
from adapters.security.gateway_token import ApprovalClaim, GatewayTokenIssuer
from application.authorization.rbac.resolver import RBACService
from config.mcp_gateway import MCPGatewaySettings, load_signing_key
from core.dto.approval import SendRouteDTO
from core.enums import EnvironmentEnum

if TYPE_CHECKING:
    from config.settings import Settings

log = get_logger(__name__)

_CHECK_TIMEOUT_S = 3.0
# How soon a gateway that came up, or went down, is noticed.
_CHECK_INTERVAL_S = 15.0
# For an administrator who reads the audit, or changes a send switch.
_ADMIN_TIMEOUT_S = 30.0
# For a user's own connections. Longer than the gateway waits for a vendor.
_CONNECTION_TIMEOUT_S = 25.0


class RouteState(StrEnum):
    READY = "ready"
    # The gateway is down, or doesn't know the server. Checked again.
    UNAVAILABLE = "unavailable"
    # The gateway has another access policy. Checked again.
    POLICY_MISMATCH = "policy_mismatch"
    # A sandbox server in production.
    REFUSED = "refused"


class AuditState(StrEnum):
    """The gateway's (mcp_gateway/audit/recorder.py), or that it isn't known."""

    OK = "ok"
    DEGRADED = "degraded"
    FAILING = "failing"
    UNKNOWN = "unknown"


_AUDIT_LEVEL_AND_TEXT = {
    AuditState.OK: (logging.INFO, "The MCP gateway's audit works."),
    AuditState.DEGRADED: (
        logging.WARNING,
        "The MCP gateway's audit can't reach its database; writes are refused.",
    ),
    AuditState.FAILING: (
        logging.ERROR,
        "The MCP gateway can't save the outcome of a call anywhere; writes are refused.",
    ),
    AuditState.UNKNOWN: (logging.WARNING, "The state of the MCP gateway's audit is unknown."),
}

_LOG_LEVEL_AND_TEXT = {
    RouteState.READY: (logging.INFO, "MCP gateway confirmed the server for '%s'."),
    RouteState.UNAVAILABLE: (
        logging.WARNING,
        "MCP gateway can't confirm the server for '%s'; its tools are unavailable.",
    ),
    RouteState.POLICY_MISMATCH: (
        logging.ERROR,
        "MCP gateway has another version of the access policy; the tools of '%s' are "
        "unavailable until both services are deployed from the same version.",
    ),
    RouteState.REFUSED: (
        logging.ERROR,
        "MCP gateway route '%s' leads to a sandbox server, never used in production.",
    ),
}


class CallTokens:
    """Who a call to the gateway, or an administrator's request, is for, as of now."""

    def __init__(self, *, issuer: GatewayTokenIssuer, access: RBACService) -> None:
        self._issuer = issuer
        self._access = access

    async def issue(
        self, *, user_id: str, agent: str, approval: ApprovalClaim | None = None
    ) -> str:
        return self._issuer.issue(
            user_id=user_id,
            # Empty for a user who no longer exists, which issue() refuses.
            role=await self._access.role_of(user_id=user_id) or "",
            agent=agent,
            policy_version=self._access.policy_version,
            approval=approval,
        )

    async def issue_for_audit(self, *, user_id: str) -> str:
        return self._issuer.issue_for_audit(
            user_id=user_id,
            role=await self._access.role_of(user_id=user_id) or "",
            policy_version=self._access.policy_version,
        )

    async def issue_for_connections(self, *, user_id: str) -> str:
        return self._issuer.issue_for_connections(
            user_id=user_id,
            role=await self._access.role_of(user_id=user_id) or "",
            policy_version=self._access.policy_version,
        )

    async def issue_for_switches(self, *, user_id: str) -> str:
        return self._issuer.issue_for_switches(
            user_id=user_id,
            role=await self._access.role_of(user_id=user_id) or "",
            policy_version=self._access.policy_version,
        )


class McpGateway:
    """Process-lifetime. start() and stop() belong to the app's lifespan."""

    def __init__(
        self,
        *,
        settings: MCPGatewaySettings,
        tokens: GatewayTokenIssuer,
        access: RBACService,
        production: bool,
        check_interval_s: float,
        purge_days: int | None = None,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self.tokens = tokens
        self._access = access
        self._base_url = (settings.MCP_GATEWAY_URL or "").rstrip("/")
        self._timeout_s = settings.MCP_GATEWAY_TIMEOUT_S
        # Our name for a server -> the gateway's.
        self._routes = dict(settings.MCP_GATEWAY_ROUTES)
        self._states = dict.fromkeys(self._routes, RouteState.UNAVAILABLE)
        # By the gateway's name; only those it has told us about.
        self._sandbox: dict[str, bool] = {}
        # The integration it belongs to, if it sends from the user's own account.
        self._integrations: dict[str, str | None] = {}
        self._production = production
        self._transport = transport
        self._check_interval_s = check_interval_s
        self._checking: asyncio.Task[None] | None = None
        self.audit = GatewayAuditClient(
            base_url=self._base_url,
            tokens=CallTokens(issuer=tokens, access=access),
            timeout_s=_ADMIN_TIMEOUT_S,
        )
        self.switches = GatewaySwitchesClient(
            base_url=self._base_url,
            tokens=CallTokens(issuer=tokens, access=access),
            timeout_s=_ADMIN_TIMEOUT_S,
        )
        self.connections = GatewayConnectionsClient(
            base_url=self._base_url,
            tokens=CallTokens(issuer=tokens, access=access),
            timeout_s=_CONNECTION_TIMEOUT_S,
            send_timeout_s=settings.MCP_GATEWAY_TIMEOUT_S,
        )
        self._audit_state: AuditState | None = None
        # How long the audit keeps what calls carried; None: not known.
        self._retention_days: int | None = None
        self._purge_days = purge_days
        self._warned_retention = False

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

    def route(self, name: str) -> SendRouteDTO | None:
        """Where a server name leads, also while the gateway can't be asked."""

        target = self._routes.get(name)
        if target is None:
            return None
        return SendRouteDTO(
            server=target,
            sandbox=self._sandbox.get(target),
            needs_connection=(
                self._integrations[target] is not None if target in self._integrations else None
            ),
            integration=self._integrations.get(target),
        )

    def client_factories(self) -> dict[str, Callable[[], MCPClient]]:
        """A client factory per routed server name."""

        return {
            name: partial(
                GatewayMCPClient,
                server_name=name,
                gateway_server=target,
                url=f"{self._base_url}/servers/{target}/mcp",
                tokens=CallTokens(issuer=self.tokens, access=self._access),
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
            audit, states = await asyncio.gather(
                self._audit_of(client),
                asyncio.gather(
                    *(self._state_of(client, target) for target in self._routes.values())
                ),
            )
        self._note_audit(*audit)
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
            metadata = response.json()
            sandbox = metadata.get("juris_sandbox")
            # Absent is not null: then it isn't known.
            integration = metadata["juris_integration"]
            policy_version = metadata.get("juris_policy_version")
        except Exception:
            return RouteState.UNAVAILABLE

        if not isinstance(sandbox, bool) or not isinstance(integration, str | None):
            return RouteState.UNAVAILABLE
        self._sandbox[target] = sandbox
        self._integrations[target] = integration
        if sandbox and self._production:
            return RouteState.REFUSED
        if policy_version != self._access.policy_version:
            return RouteState.POLICY_MISMATCH
        return RouteState.READY

    def erases_within(self, days: int) -> bool:
        """
        Whether the audit is known to erase what a call carried no later than
        that many days after it.
        """

        return self._retention_days is not None and self._retention_days <= days

    async def _audit_of(self, client: httpx2.AsyncClient) -> tuple[AuditState, int | None]:
        try:
            async with asyncio.timeout(_CHECK_TIMEOUT_S):
                response = await client.get(f"{self._base_url}/health")
            response.raise_for_status()
            audit = response.json()["audit"]
            days = audit["retention_days"]
            known = isinstance(days, int) and not isinstance(days, bool) and days > 0
            return AuditState(audit["state"]), days if known else None
        except Exception:
            return AuditState.UNKNOWN, None

    def _note_audit(self, state: AuditState, retention_days: int | None) -> None:
        metrics.set_mcp_audit_state(state, states=AuditState)
        if state is not self._audit_state:
            log.log(
                *_AUDIT_LEVEL_AND_TEXT[state],
                extra={"operation": "mcp_gateway_check", "audit_state": state.value},
            )
        self._audit_state = state

        self._retention_days = retention_days
        too_long = self._purge_days is not None and not self.erases_within(self._purge_days)
        if too_long and not self._warned_retention:
            log.warning(
                "The MCP gateway keeps what calls carried for longer than "
                "CONVERSATION_PURGE_DAYS, or doesn't say how long. Users are not told when "
                "a deleted chat is gone for good (AUDIT_RETENTION_DAYS of the gateway).",
                extra={
                    "operation": "mcp_gateway_check",
                    "retention_days": retention_days,
                    "purge_days": self._purge_days,
                },
            )
        self._warned_retention = too_long

    async def _keep_checking(self) -> None:
        while True:
            await asyncio.sleep(self._check_interval_s)
            await self.check()


def build_mcp_gateway(*, settings: Settings, access: RBACService) -> McpGateway | None:
    """None while the gateway is off."""

    gateway = settings.mcp_gateway
    signing_key = gateway.signing_key
    if not gateway.MCP_GATEWAY_ENABLED or signing_key is None:
        return None

    secondary = gateway.secondary_key
    return McpGateway(
        settings=gateway,
        tokens=GatewayTokenIssuer(
            signing_key=load_signing_key(signing_key),
            secondary_key=load_signing_key(secondary) if secondary is not None else None,
            issuer=gateway.MCP_GATEWAY_TOKEN_ISSUER,
            ttl_s=gateway.MCP_GATEWAY_TOKEN_TTL_S,
        ),
        access=access,
        production=settings.app.ENVIRONMENT is EnvironmentEnum.PRODUCTION,
        check_interval_s=_CHECK_INTERVAL_S,
        purge_days=settings.conversations.CONVERSATION_PURGE_DAYS,
    )
