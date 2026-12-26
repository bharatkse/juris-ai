"""
/settings/llm: the LLM providers, their shared keys and models, and the
global role defaults. Every route needs manage_settings
(require_settings_admin; temporarily every signed-in user,
SETTINGS_OPEN_TO_ALL_USERS).

A key is sent encrypted to the key from GET /settings/llm/key-encryption
(ECIES, P-256) and is never returned: responses carry its state and last 4
characters. A provider's models come from its own model list (synced when
its key is set, on POST /providers/{provider}/sync, at startup and daily);
only ready ones can be a role's model.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from adapters.persistence.sqlalchemy.models.user import User
from adapters.security.credential_crypto import TransportEnvelope
from api.dependencies.system_settings import get_llm_models_service, require_settings_admin
from api.schemas.llm_settings import (
    EffectiveModelResponse,
    KeyEncryptionResponse,
    LLMDefaultResponse,
    LLMDefaultsResponse,
    LLMProviderResponse,
    ProviderKeyTestResponse,
    ProviderModelResponse,
    SetLLMDefaultRequest,
    SetProviderKeyRequest,
    UnavailableModelResponse,
)
from api.utilities.api_response import ApiResponse
from application.services.llm_models import (
    DefaultsView,
    DefaultView,
    LLMModelsService,
    ProviderModelsView,
)
from core.llm_models import LOCAL_PROVIDER, ModelStatusEnum
from core.llm_roles import EffectiveRole
from core.models.response import ApiResponseModel
from core.request_context import get_request_context

router = APIRouter(prefix="/settings/llm", tags=["Admin settings"])


def effective_model(role: EffectiveRole) -> EffectiveModelResponse:
    return EffectiveModelResponse(
        provider=role.config.provider,
        model=role.config.model,
        model_id=role.model_id,
        reasoning_effort=role.config.reasoning_effort,
    )


def _provider(view: ProviderModelsView) -> LLMProviderResponse:
    provider, key = view.provider, view.provider.key
    return LLMProviderResponse(
        provider=provider.provider,
        label=provider.info.label,
        needs_key=provider.info.needs_key,
        models_url=provider.info.models_url,
        hint=provider.info.hint,
        supports_latest=provider.provider != LOCAL_PROVIDER,
        key_env=provider.info.api_key_env,
        key_status=key.key_status.value if key is not None else None,
        api_key_fingerprint=key.fingerprint if key is not None else None,
        from_env=key.from_env if key is not None else False,
        key_entry=provider.info.key_entry,
        updated_at=key.updated_at if key is not None else None,
        last_synced_at=view.last_synced_at,
        last_sync_error=view.last_sync_error,
        ready_count=sum(item.model.status is ModelStatusEnum.READY for item in view.models),
        unavailable=[
            UnavailableModelResponse(
                id=item.model.id,
                model=item.model.model,
                status=item.model.status.value,
                status_detail=item.status_detail,
            )
            for item in view.models
            if item.model.status in (ModelStatusEnum.NEEDS_CHECK, ModelStatusEnum.FAILED)
        ],
        models=[
            ProviderModelResponse(
                id=item.model.id,
                model=item.model.model,
                label=item.label or item.model.model,
                roles=[role.value for role in item.roles],
                status=item.model.status.value,
                status_detail=item.status_detail,
                checked_at=item.checked_at,
                provider_created_at=item.model.provider_created_at,
                is_latest=item.is_latest,
            )
            for item in view.models
        ],
    )


def _default(view: DefaultView) -> LLMDefaultResponse:
    setting, effective = view.setting, view.effective
    reason = effective.fallback_reason
    return LLMDefaultResponse(
        provider=setting.value["provider"],
        model=setting.value["model"],
        source=setting.source,
        locked=setting.locked,
        version=setting.version,
        updated_at=setting.updated_at,
        effective=effective_model(effective),
        fallback_reason=reason.value if reason is not None else None,
    )


def _defaults(view: DefaultsView) -> LLMDefaultsResponse:
    return LLMDefaultsResponse(routing=_default(view.routing), query=_default(view.query))


@router.get(
    "/providers",
    response_model=ApiResponseModel[list[LLMProviderResponse]],
    summary="The providers: their shared keys, last model-list sync, and models",
)
async def list_providers(
    _admin: User = Depends(require_settings_admin),
    service: LLMModelsService = Depends(get_llm_models_service),
) -> ApiResponse:
    return ApiResponse(data=[_provider(view) for view in await service.providers()])


@router.post(
    "/providers/{provider}/sync",
    response_model=ApiResponseModel[LLMProviderResponse],
    summary="Fetch a provider's model list now (its new models are checked after)",
)
async def sync_provider_models(
    provider: str,
    admin: User = Depends(require_settings_admin),
    service: LLMModelsService = Depends(get_llm_models_service),
) -> ApiResponse:
    return ApiResponse(
        data=_provider(await service.refresh_models(provider=provider, user_id=admin.id))
    )


@router.post(
    "/models/{model_id}/check",
    response_model=ApiResponseModel[LLMProviderResponse],
    summary="Check a model again (in the background)",
)
async def check_provider_model(
    model_id: str,
    admin: User = Depends(require_settings_admin),
    service: LLMModelsService = Depends(get_llm_models_service),
) -> ApiResponse:
    return ApiResponse(data=_provider(await service.recheck(model_id=model_id, user_id=admin.id)))


@router.get(
    "/defaults",
    response_model=ApiResponseModel[LLMDefaultsResponse],
    summary="The global default model of each LLM role, and what it resolves to now",
)
async def get_llm_defaults(
    _admin: User = Depends(require_settings_admin),
    service: LLMModelsService = Depends(get_llm_models_service),
) -> ApiResponse:
    return ApiResponse(data=_defaults(await service.defaults()))


@router.put(
    "/defaults/{role}",
    response_model=ApiResponseModel[LLMDefaultsResponse],
    summary='Set a role\'s global default: a ready model, or "latest" (not for local)',
)
async def set_llm_default(
    role: str,
    request: SetLLMDefaultRequest,
    admin: User = Depends(require_settings_admin),
    service: LLMModelsService = Depends(get_llm_models_service),
) -> ApiResponse:
    view = await service.set_default(
        role=role,
        provider=request.provider,
        model=request.model,
        user_id=admin.id,
        request_id=get_request_context().request_id,
    )
    return ApiResponse(data=_defaults(view))


@router.get(
    "/key-encryption",
    response_model=ApiResponseModel[KeyEncryptionResponse],
    summary="The public key the browser encrypts a provider key to",
)
async def get_key_encryption(
    _admin: User = Depends(require_settings_admin),
    service: LLMModelsService = Depends(get_llm_models_service),
) -> ApiResponse:
    view = service.transport_key()
    return ApiResponse(
        data=KeyEncryptionResponse(kid=view.kid, alg=view.alg, public_key_jwk=view.public_key_jwk)
    )


@router.put(
    "/keys/{provider}",
    response_model=ApiResponseModel[LLMProviderResponse],
    summary="Set or replace a provider's shared key (sent encrypted); its models are synced",
)
async def set_provider_key(
    provider: str,
    request: SetProviderKeyRequest,
    admin: User = Depends(require_settings_admin),
    service: LLMModelsService = Depends(get_llm_models_service),
) -> ApiResponse:
    view = await service.set_key(
        provider=provider,
        envelope=TransportEnvelope(
            kid=request.kid,
            epk_jwk=request.epk_jwk.model_dump(),
            iv=request.iv,
            ciphertext=request.ciphertext,
        ),
        actor_user_id=admin.id,
        request_id=get_request_context().request_id,
    )
    return ApiResponse(data=_provider(view))


@router.delete(
    "/keys/{provider}",
    response_model=ApiResponseModel[LLMProviderResponse],
    summary="Remove a provider's shared key",
)
async def delete_provider_key(
    provider: str,
    admin: User = Depends(require_settings_admin),
    service: LLMModelsService = Depends(get_llm_models_service),
) -> ApiResponse:
    view = await service.remove_key(
        provider=provider, actor_user_id=admin.id, request_id=get_request_context().request_id
    )
    return ApiResponse(data=_provider(view))


@router.post(
    "/keys/{provider}/test",
    response_model=ApiResponseModel[ProviderKeyTestResponse],
    summary="Test a provider's key by listing its models (no tokens used)",
)
async def test_provider_key(
    provider: str,
    admin: User = Depends(require_settings_admin),
    service: LLMModelsService = Depends(get_llm_models_service),
) -> ApiResponse:
    result = await service.test_key(provider=provider, user_id=admin.id)
    return ApiResponse(
        data=ProviderKeyTestResponse(
            ok=result.ok,
            latency_ms=result.latency_ms,
            error_code=result.error_code.value if result.error_code is not None else None,
        )
    )
