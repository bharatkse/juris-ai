"""
The user's own Gmail connection, which the MCP gateway keeps: no token of Google
passes through here. Needs the permission to send.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from adapters.clients.mcp.gateway_connections import GatewayConnectionsClient
from adapters.persistence.sqlalchemy.models.user import User
from adapters.security.gmail_flow import issue_flow, read_flow
from api.dependencies.mcp_gateway import get_gmail_connections, require_sender
from api.schemas.connections import (
    GmailDisconnectedResponse,
    GmailSignInRequest,
    GmailSignInResponse,
    GmailSignInResult,
    GmailSignInResultResponse,
    GmailStatusResponse,
)
from api.utilities.api_response import ApiResponse
from core.dto.clients.gmail_connection import GmailStatusDTO
from core.exceptions.mcp import ConnectionsUnavailableError, GmailNotAvailableError
from core.models.response import ApiResponseModel

router = APIRouter(prefix="/connections/gmail", tags=["Connections"])

# An address, or a secret of the sign-in.
_NO_STORE = {"Cache-Control": "no-store"}


@router.get(
    "",
    response_model=ApiResponseModel[GmailStatusResponse],
    summary="Whether Gmail is connected, and which address",
)
async def get_gmail_connection(
    user: User = Depends(require_sender),
    connections: GatewayConnectionsClient | None = Depends(get_gmail_connections),
) -> ApiResponse:
    found = (
        await connections.status(user_id=user.id)
        if connections is not None
        else GmailStatusDTO(available=False)
    )
    return ApiResponse(
        data=GmailStatusResponse.model_validate(found, from_attributes=True), headers=_NO_STORE
    )


@router.post(
    "/start",
    response_model=ApiResponseModel[GmailSignInResponse],
    summary="Start connecting Gmail",
)
async def start_gmail_sign_in(
    user: User = Depends(require_sender),
    connections: GatewayConnectionsClient | None = Depends(get_gmail_connections),
) -> ApiResponse:
    """409 ALREADY_CONNECTED while Gmail is connected. Ends after 10 minutes."""

    if connections is None:
        raise GmailNotAvailableError
    started = await connections.start(user_id=user.id)
    return ApiResponse(
        data=GmailSignInResponse(
            url=started.url, flow=issue_flow(user_id=user.id, browser=started.browser)
        ),
        headers=_NO_STORE,
    )


@router.post(
    "/finish",
    response_model=ApiResponseModel[GmailSignInResultResponse],
    summary="Finish connecting Gmail with what Google sent back",
)
async def finish_gmail_sign_in(
    body: GmailSignInRequest,
    connections: GatewayConnectionsClient | None = Depends(get_gmail_connections),
) -> ApiResponse:
    """
    Without an access token: Google's POST doesn't bring the session along. The
    `flow` from `/start` says who it is for. It works once.
    """

    if connections is None:
        raise GmailNotAvailableError
    flow = read_flow(body.flow)
    if flow is None:
        return ApiResponse(data=GmailSignInResultResponse(result=GmailSignInResult.EXPIRED))
    user_id, browser = flow
    try:
        result = GmailSignInResult(
            await connections.finish(
                user_id=user_id, state=body.state, browser=browser, code=body.code
            )
        )
    except (ConnectionsUnavailableError, ValueError):
        result = GmailSignInResult.UNAVAILABLE
    return ApiResponse(data=GmailSignInResultResponse(result=result))


@router.delete(
    "",
    response_model=ApiResponseModel[GmailDisconnectedResponse],
    summary="Disconnect Gmail",
)
async def disconnect_gmail(
    user: User = Depends(require_sender),
    connections: GatewayConnectionsClient | None = Depends(get_gmail_connections),
) -> ApiResponse:
    """
    Deletes the connection and everything kept with it. Emails that wait for a
    confirmation are not sent.
    """

    if connections is None:
        raise GmailNotAvailableError
    return ApiResponse(
        data=GmailDisconnectedResponse(revoked=await connections.disconnect(user_id=user.id))
    )
