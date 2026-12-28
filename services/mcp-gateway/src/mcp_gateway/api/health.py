"""
Liveness. Healthy means the gateway answers; a server that is down is shown,
not counted, because the gateway keeps working for the others.
"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from mcp_gateway.registry.loader import ServerRegistry
from mcp_gateway.upstream.client import LiveToolCatalog

_STATES = {True: "available", False: "unavailable", None: "unchecked"}


def health_route(*, registry: ServerRegistry, catalog: LiveToolCatalog) -> Route:
    async def health(_: Request) -> JSONResponse:
        return JSONResponse(
            {
                "status": "ok",
                "servers": {
                    server.name: _STATES[catalog.is_available(server)]
                    for server in registry.servers()
                },
            }
        )

    return Route("/health", health, methods=["GET"])
