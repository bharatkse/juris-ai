"""Builds the Gmail part from the settings. None unless its server is enabled."""

from __future__ import annotations

from dataclasses import dataclass

import httpx2
from sqlalchemy.ext.asyncio import AsyncEngine

from mcp_gateway.audit.keys import load_audit_keys
from mcp_gateway.config import GatewaySettings
from mcp_gateway.google.budget import RequestBudget
from mcp_gateway.google.client import GoogleMcpClient
from mcp_gateway.google.connections import ConnectionStore
from mcp_gateway.google.oauth import GoogleOAuth
from mcp_gateway.google.sender import GmailSender
from mcp_gateway.google.settings import enabled_google_server, load_google_config
from mcp_gateway.registry.loader import ServerRegistry
from mcp_gateway.sends.store import ApprovalStore
from mcp_gateway.upstream.egress import EgressGuardTransport


@dataclass(frozen=True, slots=True)
class Google:
    server: str
    connections: ConnectionStore
    sender: GmailSender
    budget: RequestBudget


def build_google(
    settings: GatewaySettings,
    *,
    registry: ServerRegistry,
    operator: AsyncEngine,
    writer: AsyncEngine,
    approvals: ApprovalStore,
) -> Google | None:
    server = enabled_google_server(settings, registry)
    if server is None:
        return None
    audit_keys = load_audit_keys(settings)
    config = load_google_config(settings, server=server, audit_keys=audit_keys)

    def transport() -> httpx2.AsyncBaseTransport:
        return EgressGuardTransport(httpx2.AsyncHTTPTransport(), allowed=settings.EGRESS_ALLOWLIST)

    oauth = GoogleOAuth(config, timeout_s=settings.GOOGLE_TIMEOUT_S, transport_factory=transport)
    connections = ConnectionStore(
        operator=operator,
        writer=writer,
        oauth=oauth,
        keys=config.keys,
        index_keys=audit_keys.index,
    )
    budget = RequestBudget(
        engine=writer,
        budget=settings.GOOGLE_REQUEST_BUDGET,
        timeout_s=settings.AUDIT_SAVE_TIMEOUT_S,
    )
    sender = GmailSender(
        server=server,
        client=GoogleMcpClient(
            url=server.url,
            connect_timeout_s=settings.UPSTREAM_CONNECT_TIMEOUT_S,
            call_timeout_s=settings.UPSTREAM_CALL_TIMEOUT_S,
            transport_factory=transport,
        ),
        oauth=oauth,
        connections=connections,
        approvals=approvals,
        budget=budget,
        engine=writer,
        keys=config.keys,
        allowed_recipients=settings.RECIPIENT_ALLOWLIST,
        tool_ttl_s=settings.GOOGLE_TOOL_CACHE_TTL_S,
    )
    return Google(server=server.name, connections=connections, sender=sender, budget=budget)
