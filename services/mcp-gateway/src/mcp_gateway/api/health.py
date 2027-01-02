"""
Liveness. Healthy means the gateway answers; a server that is down is shown,
not counted, because the gateway keeps working for the others. "audit" is
"degraded" while records wait in the outbox, and "failing" while the outcome
of a call could not be saved anywhere: writes are then refused.
"retention_days" is null while erasing doesn't work: nobody can then say when
content goes.
"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from mcp_gateway.audit.eraser import Eraser
from mcp_gateway.audit.recorder import Recorder
from mcp_gateway.registry.loader import ServerRegistry
from mcp_gateway.upstream.client import LiveToolCatalog

_STATES = {True: "available", False: "unavailable", None: "unchecked"}


def health_route(
    *, registry: ServerRegistry, catalog: LiveToolCatalog, recorder: Recorder, eraser: Eraser
) -> Route:
    async def health(_: Request) -> JSONResponse:
        return JSONResponse(
            {
                "status": "ok",
                "audit": {
                    "state": recorder.state.value,
                    "retention_days": eraser.retention_days,
                },
                "servers": {
                    server.name: _STATES[catalog.is_available(server)]
                    for server in registry.servers()
                },
            }
        )

    return Route("/health", health, methods=["GET"])
