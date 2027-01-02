"""
A user's own connections and a vendor's question to them, called by juris-api
with a token that names the user:

    GET    /connections                          every integration, and the user's connection
    GET    /connections/{integration}            one of them, such as gmail
    POST   /connections/{integration}/start      where to send the browser
    POST   /connections/{integration}/finish     what the vendor sent back
    DELETE /connections/{integration}            end it
    GET    /confirmations/{approval_id}          what the vendor asks, or how it ended
    POST   /confirmations/{approval_id}          {"allow": true} or {"allow": false}

Every route works only on what belongs to the user in the token, whose role
must allow "send". A token of a tool call opens none of them.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated

from juris_authz import PolicyEngine
from pydantic import BaseModel, ConfigDict, StrictBool, StringConstraints
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from mcp_gateway.api.admin import Endpoint, Handler, admin_endpoint, error
from mcp_gateway.audit.recorder import Caller
from mcp_gateway.connections.integration import Integration, Integrations
from mcp_gateway.connections.store import AlreadyConnectedError, ConnectionsUnavailableError
from mcp_gateway.connections.tables import ACTIVE
from mcp_gateway.errors import GatewayError
from mcp_gateway.pipeline.authenticate import JwtAuthenticator
from mcp_gateway.pipeline.runner import PipelineRunner

CONNECTIONS_AUDIENCE_SUFFIX = "-connections"
SEND = "send"
_NOT_AVAILABLE = "integration_not_available"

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
    integrations: Integrations,
    runner: PipelineRunner,
    engine: PolicyEngine,
    authenticator: JwtAuthenticator,
) -> list[Route]:
    async def status_of(name: str, caller: Caller) -> dict[str, object]:
        integration = integrations.get(name)
        if integration is None:
            return {"integration": name, "available": False, "connection": None}
        store = integration.connections
        found = await store.of_user(caller.user_id)
        connection = None
        if found is not None:
            connection = {
                "id": found.id,
                "active": found.state == ACTIVE,
                "address": found.address,
                "account": store.account_hashes(found.address)[0] if found.address else None,
                "connected_at": found.connected_at.isoformat(),
            }
        return {
            "integration": name,
            "available": True,
            "server": integration.server,
            "connection": connection,
        }

    async def show_all(_: Request, caller: Caller) -> JSONResponse:
        return JSONResponse(
            {"integrations": [await status_of(name, caller) for name in integrations.known]}
        )

    async def show(request: Request, caller: Caller) -> JSONResponse:
        name = request.path_params["integration"]
        if name not in integrations.known:
            return error(404, _NOT_AVAILABLE)
        return JSONResponse(await status_of(name, caller))

    async def start(_: Request, caller: Caller, integration: Integration) -> JSONResponse:
        try:
            started = await integration.connections.start(caller.user_id)
        except AlreadyConnectedError:
            return error(409, "already_connected")
        return JSONResponse({"url": started.url, "browser": started.browser})

    async def finish(request: Request, caller: Caller, integration: Integration) -> JSONResponse:
        body = _FinishBody.model_validate_json(await request.body())
        result = await integration.connections.finish(user_id=caller.user_id, **body.model_dump())
        return JSONResponse({"result": result.value})

    async def disconnect(_: Request, caller: Caller, integration: Integration) -> JSONResponse:
        return JSONResponse({"revoked": await integration.connections.disconnect(caller.user_id)})

    def enabled(
        handler: Callable[[Request, Caller, Integration], Awaitable[JSONResponse]],
    ) -> Handler:
        async def handle(request: Request, caller: Caller) -> JSONResponse:
            integration = integrations.get(request.path_params["integration"])
            if integration is None:
                return error(404, _NOT_AVAILABLE)
            return await handler(request, caller, integration)

        return handle

    async def question(request: Request, caller: Caller) -> JSONResponse:
        approval_id = request.path_params["approval_id"]
        found = await integrations.question(approval_id=approval_id, user_id=caller.user_id)
        if found is None:
            try:
                return JSONResponse({"outcome": await runner.outcome_of(approval_id)})
            except GatewayError:
                raise ConnectionsUnavailableError from None
        _, asked = found
        return JSONResponse(
            {
                "outcome": "needs_confirmation",
                "title": asked.question.title,
                # Ours: the same text, without what a vendor changes in it.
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

    one = "/connections/{integration}"
    return [
        Route("/connections", guarded(show_all), methods=["GET"]),
        Route(one, guarded(show), methods=["GET"]),
        Route(one, guarded(enabled(disconnect)), methods=["DELETE"]),
        Route(f"{one}/start", guarded(enabled(start)), methods=["POST"]),
        Route(f"{one}/finish", guarded(enabled(finish)), methods=["POST"]),
        Route("/confirmations/{approval_id}", guarded(question), methods=["GET"]),
        Route("/confirmations/{approval_id}", guarded(answer), methods=["POST"]),
    ]
