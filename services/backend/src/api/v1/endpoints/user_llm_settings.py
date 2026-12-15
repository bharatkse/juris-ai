"""
A user's own LLM settings (/me/settings/llm): their choice per LLM role and
their own provider API keys, each 403 while an admin has it off
(llm.user_overrides_enabled, llm.user_api_keys_enabled).

Every route acts on the caller only; there is no user id in a path. A key
is sent encrypted to the transport key (GET /credential-key) and is never
returned, to the user or to an admin.
"""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Depends, Query

from adapters.persistence.sqlalchemy.models.user import User
from api.dependencies.auth import get_current_user
from api.dependencies.system_settings import get_user_llm_settings_service
from api.schemas.llm_settings import (
    CredentialKeyResponse,
    LLMModelResponse,
    LLMProviderModelsResponse,
    LLMRoleChoice,
    ProviderTestResponse,
    SetProviderCredentialRequest,
    UpdateLLMRoleRequest,
    UserLLMRoleResponse,
    UserLLMSettingsResponse,
    UserProviderKeyResponse,
)
from api.utilities.api_response import ApiResponse
from application.services.user_llm_settings import (
    UserLLMSettingsService,
    UserLLMSettingsView,
    UserRoleView,
)
from core.credentials import UserKeyStatus
from core.models.response import ApiResponseModel
from core.request_context import get_request_context

router = APIRouter(prefix="/me/settings/llm", tags=["Settings"])


def _role(view: UserRoleView) -> UserLLMRoleResponse:
    effective = view.effective
    return UserLLMRoleResponse(
        effective=LLMRoleChoice.model_validate(effective.config.to_value()),
        source=effective.source.value,
        fallback_reason=(
            effective.fallback_reason.value if effective.fallback_reason is not None else None
        ),
        choice=(
            LLMRoleChoice.model_validate(view.choice.to_value())
            if view.choice is not None
            else None
        ),
        version=view.version,
        updated_at=view.updated_at,
    )


def _settings(view: UserLLMSettingsView) -> UserLLMSettingsResponse:
    roles = {role.role.value: _role(role) for role in view.roles}
    return UserLLMSettingsResponse(
        overrides_enabled=view.overrides_enabled,
        api_keys_enabled=view.api_keys_enabled,
        routing=roles["routing"],
        query=roles["query"],
        providers=[
            LLMProviderModelsResponse(
                provider=provider.provider,
                configured=provider.configured,
                models=[LLMModelResponse.model_validate(asdict(m)) for m in provider.models],
            )
            for provider in view.providers
        ],
    )


def _key(status: UserKeyStatus) -> UserProviderKeyResponse:
    return UserProviderKeyResponse(
        provider=status.provider.value,
        has_own_key=status.has_own_key,
        global_available=status.global_available,
        api_key_fingerprint=status.fingerprint,
        updated_at=status.updated_at,
        version=status.version,
    )


@router.get(
    "",
    response_model=ApiResponseModel[UserLLMSettingsResponse],
    summary="Get the models your turns use, and your own choices",
)
async def get_my_llm_settings(
    current_user: User = Depends(get_current_user),
    service: UserLLMSettingsService = Depends(get_user_llm_settings_service),
) -> ApiResponse:
    return ApiResponse(data=_settings(await service.settings(current_user.id)))


@router.get(
    "/providers",
    response_model=ApiResponseModel[list[UserProviderKeyResponse]],
    summary="Get your own provider API keys' status (never the keys)",
)
async def list_my_provider_keys(
    current_user: User = Depends(get_current_user),
    service: UserLLMSettingsService = Depends(get_user_llm_settings_service),
) -> ApiResponse:
    return ApiResponse(data=[_key(status) for status in await service.providers(current_user.id)])


@router.get(
    "/credential-key",
    response_model=ApiResponseModel[CredentialKeyResponse],
    summary="Get the public key to encrypt your provider API key to",
)
async def get_my_credential_key(
    _current_user: User = Depends(get_current_user),
    service: UserLLMSettingsService = Depends(get_user_llm_settings_service),
) -> ApiResponse:
    return ApiResponse(data=CredentialKeyResponse.model_validate(asdict(service.transport_key())))


@router.put(
    "/providers/{provider}/credential",
    response_model=ApiResponseModel[UserProviderKeyResponse],
    summary="Set your own provider API key (sent encrypted)",
)
async def set_my_provider_key(
    provider: str,
    request: SetProviderCredentialRequest,
    current_user: User = Depends(get_current_user),
    service: UserLLMSettingsService = Depends(get_user_llm_settings_service),
) -> ApiResponse:
    status = await service.set_key(
        user_id=current_user.id,
        provider=provider,
        kid=request.kid,
        ciphertext_b64=request.ciphertext_b64,
        expected_version=request.version,
        request_id=get_request_context().request_id,
    )
    return ApiResponse(data=_key(status))


@router.delete(
    "/providers/{provider}/credential",
    response_model=ApiResponseModel[UserLLMSettingsResponse],
    summary="Remove your own provider API key; returns the models your turns now use",
)
async def delete_my_provider_key(
    provider: str,
    version: int = Query(ge=1, description="The version last read."),
    current_user: User = Depends(get_current_user),
    service: UserLLMSettingsService = Depends(get_user_llm_settings_service),
) -> ApiResponse:
    view = await service.delete_key(
        user_id=current_user.id,
        provider=provider,
        expected_version=version,
        request_id=get_request_context().request_id,
    )
    return ApiResponse(data=_settings(view))


@router.post(
    "/providers/{provider}/test",
    response_model=ApiResponseModel[ProviderTestResponse],
    summary="Check the API key your calls use works (saves nothing)",
)
async def test_my_provider_key(
    provider: str,
    current_user: User = Depends(get_current_user),
    service: UserLLMSettingsService = Depends(get_user_llm_settings_service),
) -> ApiResponse:
    result = await service.test_key(user_id=current_user.id, provider=provider)
    return ApiResponse(data=ProviderTestResponse.model_validate(asdict(result)))


@router.put(
    "/{role}",
    response_model=ApiResponseModel[UserLLMSettingsResponse],
    summary="Choose your own model for an LLM role (routing or query)",
)
async def set_my_llm_role(
    role: str,
    request: UpdateLLMRoleRequest,
    current_user: User = Depends(get_current_user),
    service: UserLLMSettingsService = Depends(get_user_llm_settings_service),
) -> ApiResponse:
    view = await service.set_role(
        user_id=current_user.id,
        role=role,
        value=request.value(),
        expected_version=request.version,
    )
    return ApiResponse(data=_settings(view))


@router.delete(
    "/{role}",
    response_model=ApiResponseModel[UserLLMSettingsResponse],
    summary="Drop your own choice for an LLM role (the default applies)",
)
async def delete_my_llm_role(
    role: str,
    version: int = Query(ge=1, description="The version last read."),
    current_user: User = Depends(get_current_user),
    service: UserLLMSettingsService = Depends(get_user_llm_settings_service),
) -> ApiResponse:
    view = await service.delete_role(user_id=current_user.id, role=role, expected_version=version)
    return ApiResponse(data=_settings(view))
