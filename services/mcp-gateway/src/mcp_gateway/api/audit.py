"""
The audit for people, called by juris-api for its admin routes:

    GET  /audit/calls               list, without content
    POST /audit/calls/search        by recipient; needs a reason
    POST /audit/calls/{id}/open     one call with its content; needs a reason

They take their own kind of token (another audience, no agent), so a token
of a tool call can't read the audit and one of these can't call a tool. The
role in it must allow "read_audit". A recipient or a reason is only ever in a
body: addresses end up in access logs.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Annotated, Any

from juris_authz import PolicyEngine
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from mcp_gateway.api.admin import Endpoint, Handler, Reason, admin_endpoint, error
from mcp_gateway.audit.reader import AuditReader, CallFilter, ReadUnavailableError
from mcp_gateway.audit.recorder import Caller
from mcp_gateway.pipeline.authenticate import JwtAuthenticator

logger = logging.getLogger(__name__)

AUDIT_AUDIENCE_SUFFIX = "-audit"
READ_AUDIT = "read_audit"

_Name = Annotated[str, StringConstraints(min_length=1, max_length=255)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Page(_Body):
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=20, ge=1, le=100)


class _ListQuery(_Page):
    user_id: _Name | None = None
    server: _Name | None = None
    tool: _Name | None = None
    outcome: _Name | None = None
    since: AwareDatetime | None = None
    until: AwareDatetime | None = None


class _SearchBody(_Page):
    recipient: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)
    ]
    reason: Reason


class _OpenBody(_Body):
    reason: Reason


def audit_routes(
    *, reader: AuditReader, engine: PolicyEngine, authenticator: JwtAuthenticator
) -> list[Route]:
    async def list_calls(request: Request, _: Caller) -> JSONResponse:
        query = _ListQuery.model_validate(dict(request.query_params))
        wanted = CallFilter(**query.model_dump(exclude={"offset", "limit"}))
        return _page(await reader.calls(wanted, offset=query.offset, limit=query.limit))

    async def search_calls(request: Request, caller: Caller) -> JSONResponse:
        body = _SearchBody.model_validate_json(await request.body())
        return _page(await reader.calls_to(reader=caller, **body.model_dump()))

    async def open_call(request: Request, caller: Caller) -> JSONResponse:
        body = _OpenBody.model_validate_json(await request.body())
        call_id = request.path_params["call_id"]
        call = await reader.open(call_id, reader=caller, reason=body.reason)
        if call is None:
            return error(404, "call_not_found")
        logger.info(
            "audit_call_opened",
            extra={"fields": {"call_id": call["call_id"], "user_id": caller.user_id}},
        )
        return JSONResponse(_plain(call))

    def guarded(handler: Handler) -> Endpoint:
        return admin_endpoint(
            handler,
            action=READ_AUDIT,
            denied="audit_read_denied",
            engine=engine,
            authenticator=authenticator,
            unavailable=(ReadUnavailableError, "audit_unavailable"),
        )

    return [
        Route("/audit/calls", guarded(list_calls), methods=["GET"]),
        Route("/audit/calls/search", guarded(search_calls), methods=["POST"]),
        Route("/audit/calls/{call_id}/open", guarded(open_call), methods=["POST"]),
    ]


def _page(found: tuple[list[dict[str, Any]], int]) -> JSONResponse:
    items, total = found
    return JSONResponse({"items": [_plain(item) for item in items], "total": total})


def _plain(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {name: _plain(item) for name, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value
