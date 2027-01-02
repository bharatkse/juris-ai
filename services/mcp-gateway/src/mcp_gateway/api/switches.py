"""
The send switches for people, called by juris-api for its admin routes:

    GET  /send-switches     what is off, and how many sends still run
    POST /send-switches     switch all sends, a server's or a tool's off or on;
                            needs a reason

The role in the token must allow "manage_sends".
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Self

from juris_authz import PolicyEngine
from pydantic import BaseModel, ConfigDict, StrictBool, StringConstraints, model_validator
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from mcp_gateway.api.admin import Endpoint, Handler, Reason, admin_endpoint, error
from mcp_gateway.audit.recorder import Caller
from mcp_gateway.pipeline.authenticate import JwtAuthenticator
from mcp_gateway.sends.switches import (
    SwitchesUnavailableError,
    SwitchState,
    SwitchStore,
    UnknownScopeError,
)

SWITCHES_AUDIENCE_SUFFIX = "-switches"
MANAGE_SENDS = "manage_sends"

_Name = Annotated[str, StringConstraints(min_length=1, max_length=255)]


class _ChangeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    server: _Name | None = None
    tool: _Name | None = None
    blocked: StrictBool
    reason: Reason

    @model_validator(mode="after")
    def _a_tool_has_a_server(self) -> Self:
        if self.tool is not None and self.server is None:
            raise ValueError("A tool needs its server.")
        return self


def switch_routes(
    *, switches: SwitchStore, engine: PolicyEngine, authenticator: JwtAuthenticator
) -> list[Route]:
    async def show(_: Request, __: Caller) -> JSONResponse:
        return JSONResponse(_plain(await switches.state()))

    async def change(request: Request, caller: Caller) -> JSONResponse:
        body = _ChangeBody.model_validate_json(await request.body())
        try:
            state = await switches.change(by=caller, **body.model_dump())
        except UnknownScopeError:
            return error(404, "switch_not_found")
        return JSONResponse(_plain(state))

    def guarded(handler: Handler) -> Endpoint:
        return admin_endpoint(
            handler,
            action=MANAGE_SENDS,
            denied="send_switches_denied",
            engine=engine,
            authenticator=authenticator,
            unavailable=(SwitchesUnavailableError, "switches_unavailable"),
        )

    return [
        Route("/send-switches", guarded(show), methods=["GET"]),
        Route("/send-switches", guarded(change), methods=["POST"]),
    ]


def _plain(state: SwitchState) -> dict[str, object]:
    return {
        "blocked_by_setting": state.blocked_by_setting,
        "switches": [
            {
                "server": switch.server,
                "tool": switch.tool,
                "blocked": switch.blocked,
                "changed_at": _iso(switch.changed_at),
                "changed_by": switch.changed_by,
            }
            for switch in state.switches
        ],
        "running": state.running,
    }


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment is not None else None
