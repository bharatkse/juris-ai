"""
What the routes for administrators share. juris-api calls them with a token of
their own kind (another audience for each, no agent), so a token of a tool call
opens none of them and one of these can't call a tool. The role in it must
allow the action.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Annotated

from juris_authz import AccessRequest, PolicyEngine
from pydantic import StringConstraints, ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

from mcp_gateway.audit.recorder import Caller
from mcp_gateway.pipeline.authenticate import (
    JwksUnavailableError,
    JwtAuthenticator,
    policy_version_of,
)

logger = logging.getLogger(__name__)

Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=500)]
Handler = Callable[[Request, Caller], Awaitable[JSONResponse]]
Endpoint = Callable[[Request], Awaitable[JSONResponse]]


def admin_endpoint(
    handler: Handler,
    *,
    action: str,
    # What a refusal is logged as.
    denied: str,
    engine: PolicyEngine,
    authenticator: JwtAuthenticator,
    # The handler's error for a database that is away, and what to answer.
    unavailable: tuple[type[Exception], str],
) -> Endpoint:
    async def caller_or_refusal(request: Request) -> Caller | JSONResponse:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        try:
            verified = (
                await authenticator.verify_token(token) if scheme.lower() == "bearer" else None
            )
        except JwksUnavailableError:
            return error(503, "keys_unavailable")
        if verified is None or verified.claims is None:
            return error(401, "unauthenticated")
        if policy_version_of(verified) != engine.policy.version:
            return error(409, "policy_version_mismatch")
        claims = verified.claims
        decision = engine.decide(
            AccessRequest(role=claims["role"], action=action), evaluates_api_only=False
        )
        if not decision.allowed:
            logger.warning(
                denied, extra={"fields": {"user_id": claims["sub"], "reason": decision.reason}}
            )
            return error(403, "not_authorized")
        return Caller(user_id=claims["sub"], role=claims["role"], token_id=claims["jti"])

    async def endpoint(request: Request) -> JSONResponse:
        caller = await caller_or_refusal(request)
        if isinstance(caller, JSONResponse):
            return caller
        try:
            return await handler(request, caller)
        except ValidationError:
            # Not what was wrong: that would repeat what was sent.
            return error(422, "invalid_request")
        except unavailable[0]:
            return error(503, unavailable[1])

    return endpoint


def error(status: int, reason: str) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    return JSONResponse({"error": reason}, status_code=status, headers=headers)
