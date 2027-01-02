"""Builds the Gmail part from the settings. None unless its server is enabled."""

from __future__ import annotations

from dataclasses import dataclass

import httpx2
from sqlalchemy.ext.asyncio import AsyncEngine

from mcp_gateway.audit.keys import load_audit_keys
from mcp_gateway.config import GatewaySettings
from mcp_gateway.google.connections import ConnectionStore
from mcp_gateway.google.oauth import GoogleOAuth
from mcp_gateway.google.settings import enabled_google_server, load_google_config
from mcp_gateway.registry.loader import ServerRegistry
from mcp_gateway.upstream.egress import EgressGuardTransport


@dataclass(frozen=True, slots=True)
class Google:
    server: str
    connections: ConnectionStore


def build_google(
    settings: GatewaySettings,
    *,
    registry: ServerRegistry,
    operator: AsyncEngine,
    writer: AsyncEngine,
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
    return Google(server=server.name, connections=connections)
