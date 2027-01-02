"""
A user's own Gmail connection and Google's question to them, called by
juris-api with a token that names the user:

    GET    /connections/gmail                  the connection, or that there is none
    POST   /connections/gmail/start            where to send the browser
    POST   /connections/gmail/finish           what Google sent back
    DELETE /connections/gmail                  end it
    GET    /confirmations/{approval_id}        what Google asks, or how it ended
    POST   /confirmations/{approval_id}        {"allow": true} or {"allow": false}

Every route works only on what belongs to the user in the token, whose role
must allow "send". A token of a tool call opens none of them.
"""

from __future__ import annotations

from typing import Annotated

from juris_authz import PolicyEngine
from pydantic import BaseModel, ConfigDict, StrictBool, StringConstraints
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from mcp_gateway.api.admin import Endpoint, Handler, admin_endpoint, error
from mcp_gateway.audit.recorder import Caller
from mcp_gateway.errors import GatewayError
from mcp_gateway.google.build import Google
from mcp_gateway.google.connections import (
    ACTIVE,
    AlreadyConnectedError,
    ConnectionsUnavailableError,
)
from mcp_gateway.pipeline.authenticate import JwtAuthenticator
from mcp_gateway.pipeline.runner import PipelineRunner

CONNECTIONS_AUDIENCE_SUFFIX = "-connections"
SEND = "send"

_Secret = Annotated[str, StringConstraints(min_length=1, max_length=4096)]


class _FinishBody(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    state: _Secret
    browser: _Secret
    code: _Secret


class _AnswerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allow: StrictBool


def connection_routes(
    *,
    google: Google | None,
    runner: PipelineRunner,
    engine: PolicyEngine,
    authenticator: JwtAuthenticator,
) -> list[Route]:
    async def show(_: Request, caller: Caller) -> JSONResponse:
        if google is None:
            return JSONResponse({"available": False, "connection": None})
        found = await google.connections.of_user(caller.user_id)
        connection = None
        if found is not None:
            connection = {
                "id": found.id,
                "active": found.state == ACTIVE,
                "address": found.address,
                "account": (
                    google.connections.account_hashes(found.address)[0] if found.address else None
                ),
                "connected_at": found.connected_at.isoformat(),
            }
        return JSONResponse({"available": True, "server": google.server, "connection": connection})

    async def start(_: Request, caller: Caller) -> JSONResponse:
        if google is None:
            return error(404, "gmail_not_available")
        try:
            started = await google.connections.start(caller.user_id)
        except AlreadyConnectedError:
            return error(409, "already_connected")
        return JSONResponse({"url": started.url, "browser": started.browser})

    async def finish(request: Request, caller: Caller) -> JSONResponse:
        if google is None:
            return error(404, "gmail_not_available")
        body = _FinishBody.model_validate_json(await request.body())
        result = await google.connections.finish(user_id=caller.user_id, **body.model_dump())
        return JSONResponse({"result": result.value})

    async def disconnect(_: Request, caller: Caller) -> JSONResponse:
        if google is None:
            return error(404, "gmail_not_available")
        revoked = await google.connections.disconnect(caller.user_id)
        return JSONResponse({"revoked": revoked})

    async def question(request: Request, caller: Caller) -> JSONResponse:
        approval_id = request.path_params["approval_id"]
        asked = (
            await google.sender.question(approval_id=approval_id, user_id=caller.user_id)
            if google is not None
            else None
        )
        if asked is None:
            try:
                return JSONResponse({"outcome": await runner.outcome_of(approval_id)})
            except GatewayError:
                raise ConnectionsUnavailableError from None
        return JSONResponse(
            {
                "outcome": "needs_confirmation",
                "title": asked.question.title,
                # Ours: the same text, without what Google changes in an address.
                "text": asked.shown,
                "expires_at": asked.expires_at.isoformat(),
            }
        )

    async def answer(request: Request, caller: Caller) -> JSONResponse:
        body = _AnswerBody.model_validate_json(await request.body())
        try:
            return JSONResponse(
                await runner.answer_question(
                    caller, approval_id=request.path_params["approval_id"], allow=body.allow
                )
            )
        except GatewayError:
            # The database, before the confirming call: nothing was sent.
            raise ConnectionsUnavailableError from None

    def guarded(handler: Handler) -> Endpoint:
        return admin_endpoint(
            handler,
            action=SEND,
            denied="connection_request_denied",
            engine=engine,
            authenticator=authenticator,
            unavailable=(ConnectionsUnavailableError, "connections_unavailable"),
        )

    return [
        Route("/connections/gmail", guarded(show), methods=["GET"]),
        Route("/connections/gmail", guarded(disconnect), methods=["DELETE"]),
        Route("/connections/gmail/start", guarded(start), methods=["POST"]),
        Route("/connections/gmail/finish", guarded(finish), methods=["POST"]),
        Route("/confirmations/{approval_id}", guarded(question), methods=["GET"]),
        Route("/confirmations/{approval_id}", guarded(answer), methods=["POST"]),
    ]
