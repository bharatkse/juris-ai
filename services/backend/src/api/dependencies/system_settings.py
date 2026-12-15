"""
Dependencies for the runtime settings admin API, a user's own LLM settings
(/me/settings/llm) and GET /capabilities.

RuntimeSettingsService, RagRuntime and the provider key objects (the
credential store, the transport keyring, the key prober) are
process-lifetime objects built in main.py's lifespan and read from
app.state, never built per request.
"""

from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.session import get_db_session
from api.dependencies.auth import get_current_user
from api.dependencies.authorization import get_authorization_service
from application.authorization.service import AuthorizationService
from application.authorization.settings_access import SettingsAccessPolicy
from application.services.capabilities import CapabilitiesService
from application.services.llm_credentials import LLMCredentialService
from application.services.system_settings import RuntimeSettingsPort, SystemSettingsService
from application.services.user_llm_settings import UserLLMSettingsService
from config.settings import get_settings
from core.exceptions.httpx import ForbiddenError
from wiring.factories.llm_resolver import hosted_providers_in_use


def get_runtime_settings(request: Request) -> RuntimeSettingsPort:
    runtime: RuntimeSettingsPort = request.app.state.runtime_settings
    return runtime


def get_settings_access_policy(
    authorization: AuthorizationService = Depends(get_authorization_service),
) -> SettingsAccessPolicy:
    return SettingsAccessPolicy(
        authorization=authorization,
        open_to_all_users=get_settings().security.SETTINGS_OPEN_TO_ALL_USERS,
    )


async def require_settings_admin(
    current_user: User = Depends(get_current_user),
    access: SettingsAccessPolicy = Depends(get_settings_access_policy),
) -> User:
    """
    The caller, if they may manage settings (SettingsAccessPolicy: their DB
    role grants manage_settings, or SETTINGS_OPEN_TO_ALL_USERS is on); 403
    otherwise.
    """

    if not await access.can_manage(user_id=current_user.id):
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
    settings = runtime.settings
    return LLMCredentialService(
        session,
        store=request.app.state.credential_store,
        transport=request.app.state.credential_transport,
        prober=request.app.state.provider_prober,
        providers_in_use=lambda: hosted_providers_in_use(settings, runtime.current()),
    )


def get_user_llm_settings_service(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    runtime: RuntimeSettingsPort = Depends(get_runtime_settings),
    credentials: LLMCredentialService = Depends(get_llm_credential_service),
) -> UserLLMSettingsService:
    return UserLLMSettingsService(
        session,
        runtime=runtime,
        resolver=request.app.state.user_role_resolver,
        credentials=credentials,
    )


def get_capabilities_service(
    request: Request,
    runtime: RuntimeSettingsPort = Depends(get_runtime_settings),
    access: SettingsAccessPolicy = Depends(get_settings_access_policy),
) -> CapabilitiesService:
    return CapabilitiesService(
        runtime=runtime,
        rag=request.app.state.rag_runtime,
        settings_access=access,
        # Keys can be saved only with both the storage master key and the
        # browser transport key (LLMCredentialService._writable_transport).
        key_storage_configured=request.app.state.credential_store.can_store
        and request.app.state.credential_transport is not None,
    )
