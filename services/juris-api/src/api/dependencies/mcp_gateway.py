"""
Dependencies that read the MCP gateway client built at startup.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import Request

if TYPE_CHECKING:
    from wiring.mcp_gateway import McpGateway


def _gateway(request: Request) -> McpGateway | None:
    return getattr(request.app.state, "mcp_gateway", None)


def get_gateway_jwks(request: Request) -> dict[str, Any]:
    """The public keys that check our tokens; none while the gateway is off."""

    gateway = _gateway(request)
    return gateway.tokens.jwks() if gateway is not None else {"keys": []}


def get_gateway_status(request: Request) -> dict[str, str] | None:
    """State of each server routed through the gateway; None while it is off."""

    gateway = _gateway(request)
    return gateway.status() if gateway is not None else None
