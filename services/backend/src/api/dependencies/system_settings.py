"""
Dependencies for the runtime settings admin API and GET /capabilities.

RuntimeSettingsService and RagRuntime are process-lifetime objects built
in main.py's lifespan and read from app.state, never built per request.
"""

from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.session import get_db_session
from api.dependencies.auth import get_current_user
from api.dependencies.authorization import get_authorization_service
from application.authorization.service import AuthorizationService
from application.services.capabilities import CapabilitiesService
from application.services.system_settings import RuntimeSettingsPort, SystemSettingsService
from core.enums import ActionTypeEnum
from core.exceptions.httpx import ForbiddenError


def get_runtime_settings(request: Request) -> RuntimeSettingsPort:
    runtime: RuntimeSettingsPort = request.app.state.runtime_settings
    return runtime


async def require_settings_admin(
    current_user: User = Depends(get_current_user),
    authorization: AuthorizationService = Depends(get_authorization_service),
) -> User:
    """The caller, if their DB role grants manage_settings; 403 otherwise."""

    if not await authorization.has_permission(
        user_id=current_user.id, permission=ActionTypeEnum.MANAGE_SETTINGS
    ):
        raise ForbiddenError(message="Only administrators can manage system settings.")
    return current_user


def get_system_settings_service(
    session: AsyncSession = Depends(get_db_session),
    runtime: RuntimeSettingsPort = Depends(get_runtime_settings),
) -> SystemSettingsService:
    return SystemSettingsService(session, runtime=runtime)


def get_capabilities_service(
    request: Request,
    runtime: RuntimeSettingsPort = Depends(get_runtime_settings),
    authorization: AuthorizationService = Depends(get_authorization_service),
) -> CapabilitiesService:
    return CapabilitiesService(
        runtime=runtime,
        rag=request.app.state.rag_runtime,
        authorization=authorization,
    )
