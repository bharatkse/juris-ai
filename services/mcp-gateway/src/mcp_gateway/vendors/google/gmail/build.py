"""Builds the Gmail integration from the settings."""

from __future__ import annotations

from mcp_gateway.connections.build import Parts
from mcp_gateway.connections.integration import Integration
from mcp_gateway.vendors.google.client import GoogleMcpClient
from mcp_gateway.vendors.google.gmail.calls import GmailCalls
from mcp_gateway.vendors.google.oauth import GoogleOAuth
from mcp_gateway.vendors.google.settings import load_google_config
from mcp_gateway.vendors.google.tools import CheckedTools

SEND = "https://www.googleapis.com/auth/gmail.send"


def build_gmail(parts: Parts) -> Integration:
    settings = parts.settings
    oauth = GoogleOAuth(
        load_google_config(settings, server=parts.server, redirect_setting="GOOGLE_REDIRECT_URI"),
        permissions=(SEND,),
        timeout_s=settings.GOOGLE_TIMEOUT_S,
        transport_factory=parts.transport,
    )
    client = GoogleMcpClient(
        url=parts.server.url,
        connect_timeout_s=settings.UPSTREAM_CONNECT_TIMEOUT_S,
        call_timeout_s=settings.UPSTREAM_CALL_TIMEOUT_S,
        transport_factory=parts.transport,
    )
    connections = parts.connections(oauth)
    budget = parts.budget(settings.GOOGLE_REQUEST_BUDGET)
    return Integration(
        name=parts.name,
        server=parts.server.name,
        connections=connections,
        calls=GmailCalls(
            server=parts.server.name,
            client=client,
            tools=CheckedTools(
                server=parts.server.name,
                client=client,
                budget=budget,
                ttl_s=settings.GOOGLE_TOOL_CACHE_TTL_S,
            ),
            oauth=oauth,
            connections=connections,
            questions=parts.questions(),
            budget=budget,
            allowed_recipients=settings.RECIPIENT_ALLOWLIST,
        ),
        budget=budget,
    )
