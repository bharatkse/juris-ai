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
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Annotated, Any

from juris_authz import AccessRequest, PolicyEngine
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from mcp_gateway.audit.reader import AuditReader, CallFilter, ReadUnavailableError
from mcp_gateway.audit.recorder import Caller
from mcp_gateway.pipeline.authenticate import (
    JwksUnavailableError,
    JwtAuthenticator,
    policy_version_of,
)

logger = logging.getLogger(__name__)

AUDIT_AUDIENCE_SUFFIX = "-audit"
READ_AUDIT = "read_audit"

_Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=500)]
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
    reason: _Reason


class _OpenBody(_Body):
    reason: _Reason


_Handler = Callable[[Request, Caller], Awaitable[JSONResponse]]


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
            return _error(404, "call_not_found")
        logger.info(
            "audit_call_opened",
            extra={"fields": {"call_id": call["call_id"], "user_id": caller.user_id}},
        )
        return JSONResponse(_plain(call))

    async def caller_or_refusal(request: Request) -> Caller | JSONResponse:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        try:
            verified = (
                await authenticator.verify_token(token) if scheme.lower() == "bearer" else None
            )
        except JwksUnavailableError:
            return _error(503, "keys_unavailable")
        if verified is None or verified.claims is None:
            return _error(401, "unauthenticated")
        if policy_version_of(verified) != engine.policy.version:
            return _error(409, "policy_version_mismatch")
        claims = verified.claims
        decision = engine.decide(
            AccessRequest(role=claims["role"], action=READ_AUDIT), evaluates_api_only=False
        )
        if not decision.allowed:
            logger.warning(
                "audit_read_denied",
                extra={"fields": {"user_id": claims["sub"], "reason": decision.reason}},
            )
            return _error(403, "not_authorized")
        return Caller(user_id=claims["sub"], role=claims["role"], token_id=claims["jti"])

    def guarded(handler: _Handler) -> Callable[[Request], Awaitable[JSONResponse]]:
        async def endpoint(request: Request) -> JSONResponse:
            caller = await caller_or_refusal(request)
            if isinstance(caller, JSONResponse):
                return caller
            try:
                return await handler(request, caller)
            except ValidationError:
                # Not what was wrong: that would repeat what was sent.
                return _error(422, "invalid_request")
            except ReadUnavailableError:
                return _error(503, "audit_unavailable")

        return endpoint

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


def _error(status: int, reason: str) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    return JSONResponse({"error": reason}, status_code=status, headers=headers)
