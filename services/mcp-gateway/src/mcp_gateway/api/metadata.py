"""
Protected resource metadata (RFC 9728), one document per server endpoint.

Public, as the RFC requires: a 401 points here. It names no
``authorization_servers``: there is no OAuth login yet (Phase 6), and tokens
come only from juris-api.
"""

from __future__ import annotations

from mcp.server.auth.routes import build_resource_metadata_url
from pydantic import AnyHttpUrl
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from mcp_gateway.errors import UnknownServerError
from mcp_gateway.registry.loader import ServerRegistry

METADATA_PATH = "/.well-known/oauth-protected-resource/servers/{server}/mcp"


def resource_url(public_url: AnyHttpUrl, server: str) -> AnyHttpUrl:
    return AnyHttpUrl(f"{str(public_url).rstrip('/')}/servers/{server}/mcp")


def metadata_url(public_url: AnyHttpUrl, server: str) -> AnyHttpUrl:
    return build_resource_metadata_url(resource_url(public_url, server))


def metadata_route(
    *, registry: ServerRegistry, public_url: AnyHttpUrl, policy_version: str
) -> Route:
    async def protected_resource_metadata(request: Request) -> JSONResponse:
        name = request.path_params["server"]
        try:
            entry = registry.server(name)
        except UnknownServerError:
            return JSONResponse({"error": "unknown_server"}, status_code=404)

        return JSONResponse(
            {
                "resource": str(resource_url(public_url, name)),
                "bearer_methods_supported": ["header"],
                "resource_name": f"Juris-AI MCP gateway: {name}",
                # Ours, not the RFC's: juris-api checks it before it uses
                # a server, and never uses a sandbox in production.
                "juris_sandbox": entry.sandbox,
                # Whether it sends from the user's own account, which has to be
                # connected first (connections.py).
                "juris_needs_connection": entry.vendor is not None,
                # Also ours: calls decided with another version are refused,
                # so juris-api doesn't offer the server's tools until it has
                # the same one.
                "juris_policy_version": policy_version,
            }
        )

    return Route(METADATA_PATH, protected_resource_metadata, methods=["GET"])
