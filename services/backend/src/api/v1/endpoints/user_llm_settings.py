"""
A user's own LLM settings (/me/settings/llm): which model plans and which
answers for them, picked from the global model list, or the global default.
While llm.user_overrides_enabled is off the GET shows the defaults
(overrides_enabled false) and a pick is refused (403).

Every route acts on the caller only; there is no user id in a path.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends

from adapters.persistence.sqlalchemy.models.user import User
from api.dependencies.auth import get_current_user
from api.dependencies.system_settings import get_user_llm_settings_service
from api.schemas.llm_settings import (
    EffectiveModelResponse,
    SetUserLLMRoleRequest,
    UserLLMModelResponse,
    UserLLMProviderResponse,
    UserLLMRoleResponse,
    UserLLMSettingsResponse,
)
from api.utilities.api_response import ApiResponse
from api.v1.endpoints.llm_settings import effective_model
from application.services.user_llm_settings import (
    UserLLMSettingsService,
    UserLLMSettingsView,
    UserRoleView,
)
from core.llm_models import KeyStatusEnum
from core.models.response import ApiResponseModel

router = APIRouter(prefix="/me/settings/llm", tags=["Settings"])

_UNAVAILABLE: dict[KeyStatusEnum, Literal["no_key", "key_invalid"]] = {
    KeyStatusEnum.NONE: "no_key",
    KeyStatusEnum.INVALID: "key_invalid",
}


def _role(view: UserRoleView) -> UserLLMRoleResponse:
    role = view.effective
    return UserLLMRoleResponse(
        effective=effective_model(role),
        source=role.source.value,
        picked=(
            EffectiveModelResponse(
                provider=view.picked.provider,
                model=view.picked.model,
                model_id=view.picked.id,
                reasoning_effort=view.picked_reasoning_effort,
            )
            if view.picked is not None
            else None
        ),
        fallback_reason=role.fallback_reason.value if role.fallback_reason is not None else None,
        default=effective_model(view.default),
        default_is_latest=view.default_is_latest,
    )


def _settings(view: UserLLMSettingsView) -> UserLLMSettingsResponse:
    return UserLLMSettingsResponse(
        overrides_enabled=view.overrides_enabled,
        planning=_role(view.planning),
        answer=_role(view.answer),
        providers=[
            UserLLMProviderResponse(
                provider=provider.provider,
                label=provider.label,
                usable=provider.usable,
                unavailable_reason=_UNAVAILABLE.get(provider.unavailable_reason)
                if provider.unavailable_reason is not None
                else None,
                key_entry=provider.key_entry,
                key_env=provider.key_env,
                hint=provider.hint,
                supports_latest=provider.supports_latest,
            )
            for provider in view.providers
        ],
        models_by_provider={
            provider: [
                UserLLMModelResponse(
                    id=item.model.id,
                    model=item.model.model,
                    label=item.info.label or item.model.model,
                    roles=[role.value for role in item.info.roles],
                    supports_structured_output=item.info.supports_structured_output,
                    reasoning=item.info.reasoning,
                    is_latest=item.is_latest,
                    selectable=item.selectable,
                    context_window=item.info.context_window,
                    max_output_tokens=item.info.max_output_tokens,
                    input_price_per_mtok=item.info.input_price_per_mtok,
                    output_price_per_mtok=item.info.output_price_per_mtok,
                    reasoning_efforts=list(item.info.reasoning_efforts),
                    default_reasoning_effort=item.info.default_reasoning_effort,
                )
                for item in models
            ]
            for provider, models in view.models_by_provider.items()
        },
    )


@router.get(
    "",
    response_model=ApiResponseModel[UserLLMSettingsResponse],
    summary="Which model plans and which answers for me, and the models I can pick",
)
async def get_my_llm_settings(
    current_user: User = Depends(get_current_user),
    service: UserLLMSettingsService = Depends(get_user_llm_settings_service),
) -> ApiResponse:
    return ApiResponse(data=_settings(await service.settings(current_user.id)))


@router.put(
    "/roles/{role}",
    response_model=ApiResponseModel[UserLLMSettingsResponse],
    summary="Pick my model for a role (routing: planning, query: answers); null: the default",
)
async def set_my_llm_role(
    role: str,
    request: SetUserLLMRoleRequest,
    current_user: User = Depends(get_current_user),
    service: UserLLMSettingsService = Depends(get_user_llm_settings_service),
) -> ApiResponse:
    view = await service.set_role(
        user_id=current_user.id,
        role=role,
        model_id=request.model_id,
        reasoning_effort=request.reasoning_effort,
    )
    return ApiResponse(data=_settings(view))
