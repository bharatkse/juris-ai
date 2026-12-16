"""
A user's own LLM settings (/me/settings/llm): which model plans and which
answers for them, picked from the global model list, or the global default.
403 while llm.user_overrides_enabled is off.

Every route acts on the caller only; there is no user id in a path.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from adapters.persistence.sqlalchemy.models.user import User
from api.dependencies.auth import get_current_user
from api.dependencies.system_settings import get_user_llm_settings_service
from api.schemas.llm_settings import (
    SetUserLLMRoleRequest,
    UserLLMModelResponse,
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
from core.models.response import ApiResponseModel

router = APIRouter(prefix="/me/settings/llm", tags=["Settings"])


def _role(view: UserRoleView) -> UserLLMRoleResponse:
    role = view.effective
    return UserLLMRoleResponse(
        effective=effective_model(role),
        source=role.source.value,
        picked_model_id=role.picked_model_id,
        fallback_reason=role.fallback_reason.value if role.fallback_reason is not None else None,
        default=effective_model(view.default),
        default_is_latest=view.default_is_latest,
    )


def _settings(view: UserLLMSettingsView) -> UserLLMSettingsResponse:
    return UserLLMSettingsResponse(
        planning=_role(view.planning),
        answer=_role(view.answer),
        models=[
            UserLLMModelResponse(
                id=item.model.id,
                provider=item.model.provider,
                model=item.model.model,
                is_latest=item.is_latest,
            )
            for item in view.models
        ],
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
    view = await service.set_role(user_id=current_user.id, role=role, model_id=request.model_id)
    return ApiResponse(data=_settings(view))
