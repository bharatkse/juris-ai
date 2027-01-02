"""
The user's own connections to integrations such as Gmail, which the MCP gateway
keeps: no token of a vendor passes through here. Needs the permission to send.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path

from adapters.clients.mcp.gateway_connections import GatewayConnectionsClient
from adapters.persistence.sqlalchemy.models.user import User
from adapters.security.connection_flow import issue_flow, read_flow
from api.dependencies.mcp_gateway import get_connections, require_sender
from api.schemas.connections import (
    ConnectionSignInRequest,
    ConnectionSignInResponse,
    ConnectionSignInResult,
    ConnectionSignInResultResponse,
    DisconnectedResponse,
    IntegrationResponse,
    IntegrationsResponse,
)
from api.utilities.api_response import ApiResponse
from core.dto.clients.connection import ConnectionStatusDTO
from core.exceptions.mcp import ConnectionsUnavailableError, IntegrationNotAvailableError
from core.models.response import ApiResponseModel

router = APIRouter(prefix="/connections", tags=["Connections"])

# An address, or a secret of the sign-in.
_NO_STORE = {"Cache-Control": "no-store"}

IntegrationName = Annotated[
    str,
    Path(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$", description="Such as `gmail`."),
]


@router.get(
    "",
    response_model=ApiResponseModel[IntegrationsResponse],
    summary="Every integration, and the user's connections",
)
async def list_integrations(
    user: User = Depends(require_sender),
    connections: GatewayConnectionsClient | None = Depends(get_connections),
) -> ApiResponse:
    found = await connections.all(user_id=user.id) if connections is not None else ()
    return ApiResponse(
        data=IntegrationsResponse(
            integrations=[
                IntegrationResponse.model_validate(one, from_attributes=True) for one in found
            ]
        ),
        headers=_NO_STORE,
    )


@router.get(
    "/{integration}",
    response_model=ApiResponseModel[IntegrationResponse],
    summary="Whether an integration is connected, and which address",
)
async def get_connection(
    integration: IntegrationName,
    user: User = Depends(require_sender),
    connections: GatewayConnectionsClient | None = Depends(get_connections),
) -> ApiResponse:
    found = (
        await connections.status(integration, user_id=user.id)
        if connections is not None
        else ConnectionStatusDTO(integration=integration, available=False)
    )
    return ApiResponse(
        data=IntegrationResponse.model_validate(found, from_attributes=True), headers=_NO_STORE
    )


@router.post(
    "/{integration}/start",
    response_model=ApiResponseModel[ConnectionSignInResponse],
    summary="Start connecting an integration",
)
async def start_sign_in(
    integration: IntegrationName,
    user: User = Depends(require_sender),
    connections: GatewayConnectionsClient | None = Depends(get_connections),
) -> ApiResponse:
    """409 ALREADY_CONNECTED while it is connected. Ends after 10 minutes."""

    if connections is None:
        raise IntegrationNotAvailableError
    started = await connections.start(integration, user_id=user.id)
    return ApiResponse(
        data=ConnectionSignInResponse(
            url=started.url,
            flow=issue_flow(integration=integration, user_id=user.id, browser=started.browser),
        ),
        headers=_NO_STORE,
    )


@router.post(
    "/{integration}/finish",
    response_model=ApiResponseModel[ConnectionSignInResultResponse],
    summary="Finish connecting with what the vendor sent back",
)
async def finish_sign_in(
    integration: IntegrationName,
    body: ConnectionSignInRequest,
    connections: GatewayConnectionsClient | None = Depends(get_connections),
) -> ApiResponse:
    """
    Without an access token: a vendor's POST doesn't bring the session along.
    The `flow` from `/start` says who it is for. It works once.
    """

    if connections is None:
        raise IntegrationNotAvailableError
    flow = read_flow(body.flow, integration=integration)
    if flow is None:
        return ApiResponse(
            data=ConnectionSignInResultResponse(result=ConnectionSignInResult.EXPIRED)
        )
    user_id, browser = flow
    try:
        result = ConnectionSignInResult(
            await connections.finish(
                integration, user_id=user_id, state=body.state, browser=browser, code=body.code
            )
        )
    except (ConnectionsUnavailableError, ValueError):
        result = ConnectionSignInResult.UNAVAILABLE
    return ApiResponse(data=ConnectionSignInResultResponse(result=result))


@router.delete(
    "/{integration}",
    response_model=ApiResponseModel[DisconnectedResponse],
    summary="Disconnect an integration",
)
async def disconnect(
    integration: IntegrationName,
    user: User = Depends(require_sender),
    connections: GatewayConnectionsClient | None = Depends(get_connections),
) -> ApiResponse:
    """
    Deletes the connection and everything kept with it. Messages that wait for
    a confirmation are not sent.
    """

    if connections is None:
        raise IntegrationNotAvailableError
    return ApiResponse(
        data=DisconnectedResponse(
            revoked=await connections.disconnect(integration, user_id=user.id)
        )
    )
