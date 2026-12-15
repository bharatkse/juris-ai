"""
LLM settings admin API (/admin/settings/llm): the two LLM roles (which
provider and model plan, and which answer) and the provider API keys.

Admin only (manage_settings, require_settings_admin). Registered before
system_settings' /admin/settings/{key}. A key is sent encrypted to the
transport key (GET /credential-key) and is never returned: responses carry
its source, last 4 characters and version only. Users' own keys
(/user-keys) can be listed (whose, which provider, last 4) and revoked,
never read.
"""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Depends, Query

from adapters.persistence.sqlalchemy.models.user import User
from api.dependencies.system_settings import (
    get_llm_credential_service,
    get_system_settings_service,
    require_settings_admin,
)
from api.schemas.llm_settings import (
    CredentialKeyResponse,
    LLMModelResponse,
    LLMProviderModelsResponse,
    LLMRoleResponse,
    LLMSettingsResponse,
    ProviderCredentialResponse,
    ProviderTestResponse,
    RevokedUserKeyResponse,
    SetProviderCredentialRequest,
    UpdateLLMSettingsRequest,
    UserProviderKeyItem,
    UserProviderKeyPage,
)
from api.utilities.api_response import ApiResponse
from application.services.llm_credentials import LLMCredentialService
from application.services.system_settings import (
    LLM_QUERY_KEY,
    LLM_ROUTING_KEY,
    LLMSettingsView,
    SettingChange,
    SettingView,
    SystemSettingsService,
)
from core.constants import MAX_PAGE_SIZE
from core.credentials import CredentialStatus
from core.models.response import ApiResponseModel
from core.request_context import get_request_context

router = APIRouter(
    prefix="/admin/settings/llm",
    tags=["Admin settings"],
)


def _role(view: SettingView) -> LLMRoleResponse:
    return LLMRoleResponse(
        **view.value,
        source=view.source,
        locked=view.locked,
        version=view.version,
        updated_at=view.updated_at,
    )


def _settings(view: LLMSettingsView) -> LLMSettingsResponse:
    return LLMSettingsResponse(
        routing=_role(view.routing),
        query=_role(view.query),
        providers=[
            LLMProviderModelsResponse(
                provider=provider.provider,
                configured=provider.configured,
                models=[LLMModelResponse.model_validate(asdict(m)) for m in provider.models],
            )
            for provider in view.providers
        ],
    )


def _credential(status: CredentialStatus) -> ProviderCredentialResponse:
    return ProviderCredentialResponse(
        provider=status.provider.value,
        configured=status.configured,
        source=status.source.value,
        fingerprint=status.fingerprint,
        updated_at=status.updated_at,
        version=status.version,
    )


@router.get(
    "",
    response_model=ApiResponseModel[LLMSettingsResponse],
    summary="Get the LLM roles, and the providers and models they may use",
)
async def get_llm_settings(
    _admin: User = Depends(require_settings_admin),
    service: SystemSettingsService = Depends(get_system_settings_service),
) -> ApiResponse:
    return ApiResponse(data=_settings(await service.llm()))


@router.put(
    "",
    response_model=ApiResponseModel[LLMSettingsResponse],
    summary="Change one or both LLM roles",
)
async def update_llm_settings(
    request: UpdateLLMSettingsRequest,
    admin: User = Depends(require_settings_admin),
    service: SystemSettingsService = Depends(get_system_settings_service),
) -> ApiResponse:
    changes = {
        key: SettingChange(value=role.value(), expected_version=role.version)
        for key, role in ((LLM_ROUTING_KEY, request.routing), (LLM_QUERY_KEY, request.query))
        if role is not None
    }
    view = await service.update_llm(
        changes=changes, user_id=admin.id, request_id=get_request_context().request_id
    )
    return ApiResponse(data=_settings(view))


@router.get(
    "/providers",
    response_model=ApiResponseModel[list[ProviderCredentialResponse]],
    summary="Get each provider's API key status (never the key)",
)
async def list_provider_credentials(
    _admin: User = Depends(require_settings_admin),
    service: LLMCredentialService = Depends(get_llm_credential_service),
) -> ApiResponse:
    return ApiResponse(data=[_credential(status) for status in await service.providers()])


@router.get(
    "/credential-key",
    response_model=ApiResponseModel[CredentialKeyResponse],
    summary="Get the public key to encrypt a provider API key to",
)
async def get_credential_key(
    _admin: User = Depends(require_settings_admin),
    service: LLMCredentialService = Depends(get_llm_credential_service),
) -> ApiResponse:
    return ApiResponse(data=CredentialKeyResponse.model_validate(asdict(service.transport_key())))


@router.put(
    "/providers/{provider}/credential",
    response_model=ApiResponseModel[ProviderCredentialResponse],
    summary="Set a provider's API key (sent encrypted)",
)
async def set_provider_credential(
    provider: str,
    request: SetProviderCredentialRequest,
    admin: User = Depends(require_settings_admin),
    service: LLMCredentialService = Depends(get_llm_credential_service),
) -> ApiResponse:
    await service.set(
        provider=provider,
        kid=request.kid,
        ciphertext_b64=request.ciphertext_b64,
        expected_version=request.version,
        owner_user_id=None,
        actor_user_id=admin.id,
        request_id=get_request_context().request_id,
    )
    return ApiResponse(data=_credential(await service.global_status(provider)))


@router.delete(
    "/providers/{provider}/credential",
    response_model=ApiResponseModel[ProviderCredentialResponse],
    summary="Remove a provider's stored API key (the env key applies again)",
)
async def delete_provider_credential(
    provider: str,
    version: int = Query(ge=0, description="The version last read."),
    admin: User = Depends(require_settings_admin),
    service: LLMCredentialService = Depends(get_llm_credential_service),
) -> ApiResponse:
    await service.delete(
        provider=provider,
        expected_version=version,
        owner_user_id=None,
        actor_user_id=admin.id,
        request_id=get_request_context().request_id,
    )
    return ApiResponse(data=_credential(await service.global_status(provider)))


@router.post(
    "/providers/{provider}/test",
    response_model=ApiResponseModel[ProviderTestResponse],
    summary="Check a provider's global API key works (saves nothing)",
)
async def test_provider_credential(
    provider: str,
    admin: User = Depends(require_settings_admin),
    service: LLMCredentialService = Depends(get_llm_credential_service),
) -> ApiResponse:
    result = await service.test(provider=provider, user_id=admin.id)
    return ApiResponse(data=ProviderTestResponse.model_validate(asdict(result)))


@router.get(
    "/user-keys",
    response_model=ApiResponseModel[UserProviderKeyPage],
    summary="List users' own provider API keys (never the keys)",
)
async def list_user_keys(
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=MAX_PAGE_SIZE),
    _admin: User = Depends(require_settings_admin),
    service: LLMCredentialService = Depends(get_llm_credential_service),
) -> ApiResponse:
    rows, total = await service.user_keys(offset=offset, limit=limit)
    return ApiResponse(
        data=UserProviderKeyPage(
            items=[UserProviderKeyItem.model_validate(asdict(row)) for row in rows],
            pagination={
                "offset": offset,
                "limit": limit,
                "total": total,
                "has_more": offset + limit < total,
            },
        )
    )


@router.delete(
    "/user-keys/{user_id}/{provider}",
    response_model=ApiResponseModel[RevokedUserKeyResponse],
    summary="Revoke a user's own provider API key",
)
async def revoke_user_key(
    user_id: str,
    provider: str,
    admin: User = Depends(require_settings_admin),
    service: LLMCredentialService = Depends(get_llm_credential_service),
) -> ApiResponse:
    await service.revoke(
        provider=provider,
        owner_user_id=user_id,
        actor_user_id=admin.id,
        request_id=get_request_context().request_id,
    )
    return ApiResponse(data=RevokedUserKeyResponse(user_id=user_id, provider=provider))
