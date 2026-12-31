"""
Dependencies for the runtime settings admin API, a user's own LLM settings
(/me/settings/llm) and GET /capabilities.

RuntimeSettingsService, RagRuntime, the provider key objects (the
credential store, the transport key, the model checker), the model-list
sync, the role resolver and the users' role-pick cache are process-lifetime
objects built in main.py's lifespan and read from app.state, never built per
request.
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
from application.services.llm_credentials import LLMCredentialService
from application.services.llm_models import LLMModelsService
from application.services.system_settings import RuntimeSettingsPort, SystemSettingsService
from application.services.user_llm_settings import UserLLMSettingsService
from core.enums import ActionTypeEnum
from core.exceptions.httpx import ForbiddenError


def get_runtime_settings(request: Request) -> RuntimeSettingsPort:
    runtime: RuntimeSettingsPort = request.app.state.runtime_settings
    return runtime


async def require_settings_admin(
    current_user: User = Depends(get_current_user),
    authorization: AuthorizationService = Depends(get_authorization_service),
) -> User:
    """The caller, if their role may manage settings (admin); 403 otherwise."""

    if not await authorization.has_permission(
        user_id=current_user.id, permission=ActionTypeEnum.MANAGE_SETTINGS
    ):
        raise ForbiddenError(message="Only administrators can manage system settings.")
    return current_user


def get_system_settings_service(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    runtime: RuntimeSettingsPort = Depends(get_runtime_settings),
) -> SystemSettingsService:
    # The credential store: an LLM role may only move to a provider with a key.
    return SystemSettingsService(
        session, runtime=runtime, credentials=request.app.state.credential_store
    )


def get_llm_credential_service(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    runtime: RuntimeSettingsPort = Depends(get_runtime_settings),
) -> LLMCredentialService:
    return LLMCredentialService(
        session,
        store=request.app.state.credential_store,
        transport=request.app.state.credential_transport,
        key_checker=request.app.state.model_checker,
        providers=runtime.settings.llm.LLM_PROVIDERS,
        # A new or replaced key: fetch the provider's model list, then check.
        on_key_set=request.app.state.llm_model_sync.start,
    )


def get_llm_models_service(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    runtime: RuntimeSettingsPort = Depends(get_runtime_settings),
    credentials: LLMCredentialService = Depends(get_llm_credential_service),
    settings: SystemSettingsService = Depends(get_system_settings_service),
) -> LLMModelsService:
    return LLMModelsService(
        session,
        credentials=credentials,
        sync=request.app.state.llm_model_sync,
        settings=settings,
        resolver=request.app.state.user_role_resolver,
        runtime=runtime,
        providers=runtime.settings.llm.LLM_PROVIDERS,
    )


def get_user_llm_settings_service(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    runtime: RuntimeSettingsPort = Depends(get_runtime_settings),
) -> UserLLMSettingsService:
    return UserLLMSettingsService(
        session,
        runtime=runtime,
        resolver=request.app.state.user_role_resolver,
        picks=request.app.state.user_role_picks,
    )


def get_capabilities_service(
    request: Request,
    runtime: RuntimeSettingsPort = Depends(get_runtime_settings),
    authorization: AuthorizationService = Depends(get_authorization_service),
) -> CapabilitiesService:
    return CapabilitiesService(
        runtime=runtime,
        rag=request.app.state.rag_runtime,
        authorization=authorization,
        purge=request.app.state.conversation_purge,
        mcp_audit=getattr(request.app.state, "mcp_gateway", None),
    )
