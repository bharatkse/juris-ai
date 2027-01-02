"""What a Google integration needs, from files or variables. All of it, or none."""

from __future__ import annotations

from dataclasses import dataclass

from mcp_gateway.audit.keys import AuditConfigurationError, load_secret
from mcp_gateway.config import GatewaySettings
from mcp_gateway.registry.models import ServerEntry
from mcp_gateway.upstream.egress import assert_egress_allowed


@dataclass(frozen=True, slots=True, repr=False)
class GoogleConfig:
    client_id: str
    client_secret: str
    redirect_uri: str
    authorize_url: str
    token_url: str
    revoke_url: str
    keys_url: str


def load_google_config(
    settings: GatewaySettings, *, server: ServerEntry, redirect_setting: str
) -> GoogleConfig:
    """
    ``redirect_setting`` names the integration's own callback address.
    AuditConfigurationError names what is missing, never a value.
    """

    for name in ("GOOGLE_CLIENT_ID", redirect_setting):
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
        client_id=settings.GOOGLE_CLIENT_ID,
        client_secret=load_secret(settings, "GOOGLE_CLIENT_SECRET"),
        redirect_uri=getattr(settings, redirect_setting),
        authorize_url=settings.GOOGLE_AUTHORIZE_URL,
        token_url=settings.GOOGLE_TOKEN_URL,
        revoke_url=settings.GOOGLE_REVOKE_URL,
        keys_url=settings.GOOGLE_KEYS_URL,
    )
