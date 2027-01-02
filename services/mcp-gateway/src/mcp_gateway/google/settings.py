"""What the Gmail part needs, from files or variables. All of it, or none."""

from __future__ import annotations

from dataclasses import dataclass

from juris_crypto import KeyConfigurationError, KeyRing, require_distinct

from mcp_gateway.audit.keys import (
    AuditConfigurationError,
    AuditKeys,
    load_ring,
    load_secret,
)
from mcp_gateway.config import GatewaySettings
from mcp_gateway.registry.loader import ServerRegistry
from mcp_gateway.registry.models import ServerEntry
from mcp_gateway.upstream.egress import assert_egress_allowed


@dataclass(frozen=True, slots=True, repr=False)
class GoogleConfig:
    server: ServerEntry
    client_id: str
    client_secret: str
    redirect_uri: str
    authorize_url: str
    token_url: str
    revoke_url: str
    keys_url: str
    # Wraps what is kept (tables.py).
    keys: KeyRing


def enabled_google_server(
    settings: GatewaySettings, registry: ServerRegistry
) -> ServerEntry | None:
    for server in registry.servers():
        if server.vendor == "google" and server.name in settings.ENABLED_SERVERS:
            return server
    return None


def load_connection_keys(settings: GatewaySettings, audit_keys: AuditKeys) -> KeyRing:
    keys = load_ring(settings, "CONNECTION_KEYS", purpose="connection")
    try:
        require_distinct(audit_keys.content, audit_keys.index, audit_keys.chain, keys)
    except KeyConfigurationError as exc:
        raise AuditConfigurationError(str(exc)) from None
    return keys


def load_google_config(
    settings: GatewaySettings, *, server: ServerEntry, audit_keys: AuditKeys
) -> GoogleConfig:
    """AuditConfigurationError names what is missing, never a value."""

    for name in ("GOOGLE_CLIENT_ID", "GOOGLE_REDIRECT_URI"):
        if not getattr(settings, name):
            raise AuditConfigurationError(f"MCP_GATEWAY_{name} is not set.")
    for url in (
        server.url,
        settings.GOOGLE_TOKEN_URL,
        settings.GOOGLE_REVOKE_URL,
        settings.GOOGLE_KEYS_URL,
    ):
        assert_egress_allowed(url, allowed=settings.EGRESS_ALLOWLIST)
    return GoogleConfig(
        server=server,
        client_id=settings.GOOGLE_CLIENT_ID,
        client_secret=load_secret(settings, "GOOGLE_CLIENT_SECRET"),
        redirect_uri=settings.GOOGLE_REDIRECT_URI,
        authorize_url=settings.GOOGLE_AUTHORIZE_URL,
        token_url=settings.GOOGLE_TOKEN_URL,
        revoke_url=settings.GOOGLE_REVOKE_URL,
        keys_url=settings.GOOGLE_KEYS_URL,
        keys=load_connection_keys(settings, audit_keys),
    )
