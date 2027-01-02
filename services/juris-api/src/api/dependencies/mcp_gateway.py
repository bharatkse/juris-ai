"""
Dependencies that read the MCP gateway client built at startup, and who may
read its audit, change its send switches and connect Gmail.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import Depends, Request

from adapters.clients.mcp.gateway_connections import GatewayConnectionsClient
from adapters.persistence.sqlalchemy.models.user import User
from api.dependencies.auth import get_current_user
from api.dependencies.authorization import get_authorization_service
from application.authorization.service import AuthorizationService
from application.services.mcp_audit import McpAuditService
from application.services.send_switches import SendSwitchesService
from core.enums import ActionTypeEnum
from core.exceptions.httpx import ForbiddenError

if TYPE_CHECKING:
    from wiring.mcp_gateway import McpGateway


def _gateway(request: Request) -> McpGateway | None:
    return getattr(request.app.state, "mcp_gateway", None)


def get_gateway_jwks(request: Request) -> dict[str, Any]:
    """The public keys that check our tokens; none while the gateway is off."""

    gateway = _gateway(request)
    return gateway.tokens.jwks() if gateway is not None else {"keys": []}


def get_gateway_status(request: Request) -> dict[str, str] | None:
    """State of each server routed through the gateway; None while it is off."""

    gateway = _gateway(request)
    return gateway.status() if gateway is not None else None


async def require_audit_reader(
    current_user: User = Depends(get_current_user),
    authorization: AuthorizationService = Depends(get_authorization_service),
) -> User:
    """The caller, if their role may read the audit; 403 otherwise."""

    if not await authorization.has_permission(
        user_id=current_user.id, permission=ActionTypeEnum.READ_AUDIT
    ):
        raise ForbiddenError(message="Only administrators can read the audit of tool calls.")
    return current_user


def get_mcp_audit_service(request: Request) -> McpAuditService:
    gateway = _gateway(request)
    return McpAuditService(audit=gateway.audit if gateway is not None else None)


async def require_sender(
    current_user: User = Depends(get_current_user),
    authorization: AuthorizationService = Depends(get_authorization_service),
) -> User:
    """The caller, if their role may send messages; 403 otherwise."""

    if not await authorization.has_permission(
        user_id=current_user.id, permission=ActionTypeEnum.SEND
    ):
        raise ForbiddenError(message="You are not allowed to send messages.")
    return current_user


def get_gmail_connections(request: Request) -> GatewayConnectionsClient | None:
    """None while the gateway is off."""

    gateway = _gateway(request)
    return gateway.connections if gateway is not None else None


async def require_sends_manager(
    current_user: User = Depends(get_current_user),
    authorization: AuthorizationService = Depends(get_authorization_service),
) -> User:
    """The caller, if their role may switch sends off and on; 403 otherwise."""

    if not await authorization.has_permission(
        user_id=current_user.id, permission=ActionTypeEnum.MANAGE_SENDS
    ):
        raise ForbiddenError(message="Only administrators can switch sending off or on.")
    return current_user


def get_send_switches_service(request: Request) -> SendSwitchesService:
    gateway = _gateway(request)
    return SendSwitchesService(switches=gateway.switches if gateway is not None else None)
