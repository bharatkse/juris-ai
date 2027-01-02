"""
Liveness. Healthy means the gateway answers; a server that is down is shown,
not counted, because the gateway keeps working for the others. "audit" is
"degraded" while records wait in the outbox, and "failing" while the outcome
of a call could not be saved anywhere: writes are then refused.
"retention_days" is null while erasing doesn't work: nobody can then say when
content goes. "writes_blocked" is MCP_GATEWAY_BLOCK_WRITES, not the stored switches,
which GET /send-switches shows. "google" is null unless Gmail is enabled; its
requests are those of the last 24 hours (google/budget.py), null if they can't be
counted, and then nothing is sent.
"""

from __future__ import annotations

import asyncio

from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from mcp_gateway.audit.eraser import Eraser
from mcp_gateway.audit.recorder import Recorder
from mcp_gateway.google.build import Google
from mcp_gateway.google.upkeep import details_overdue
from mcp_gateway.registry.loader import ServerRegistry
from mcp_gateway.upstream.client import LiveToolCatalog

_STATES = {True: "available", False: "unavailable", None: "unchecked"}


def health_route(
    *,
    registry: ServerRegistry,
    catalog: LiveToolCatalog,
    recorder: Recorder,
    eraser: Eraser,
    block_writes: bool,
    google: Google | None,
    operator: AsyncEngine,
) -> Route:
    async def gmail() -> dict[str, object] | None:
        if google is None:
            return None
        used, overdue = await asyncio.gather(google.budget.used(), details_overdue(operator))
        return {
            "requests": used,
            "request_budget": google.budget.budget,
            "details_overdue": overdue,
        }

    async def health(_: Request) -> JSONResponse:
        return JSONResponse(
            {
                "status": "ok",
                "audit": {
                    "state": recorder.state.value,
                    "retention_days": eraser.retention_days,
                },
                "writes_blocked": block_writes,
                "google": await gmail(),
                "servers": {
                    server.name: _STATES[catalog.is_available(server)]
                    for server in registry.servers()
                },
            }
        )

    return Route("/health", health, methods=["GET"])
