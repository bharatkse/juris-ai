"""
Runtime settings admin API (system_settings). Admin only: the caller's DB
role must grant manage_settings (require_settings_admin). Every write is
validated, version-checked and audited by SystemSettingsService.
"""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Depends, Query

from adapters.persistence.sqlalchemy.models.user import User
from api.dependencies.system_settings import get_system_settings_service, require_settings_admin
from api.schemas.system_settings import (
    SystemSettingResponse,
    TestLocalLLMRequest,
    TestLocalLLMResponse,
    UpdateSystemSettingRequest,
)
from api.schemas.token_usage import (
    QuotaSettingsResponse,
    RoleQuotaLimitResponse,
    UpdateQuotaSettingsRequest,
    UserQuotaOverrideResponse,
)
from api.utilities.api_response import ApiResponse
from application.services.system_settings import SettingView, SystemSettingsService
from core.models.response import ApiResponseModel
from core.quota import QUOTA_WINDOWS
from core.request_context import get_request_context

router = APIRouter(
    prefix="/admin/settings",
    tags=["Admin settings"],
)


def _response(view: SettingView) -> SystemSettingResponse:
    return SystemSettingResponse.model_validate({**asdict(view), "choices": list(view.choices)})


@router.get(
    "",
    response_model=ApiResponseModel[list[SystemSettingResponse]],
    summary="List runtime settings",
)
async def list_settings(
    _admin: User = Depends(require_settings_admin),
    service: SystemSettingsService = Depends(get_system_settings_service),
) -> ApiResponse:
    return ApiResponse(data=[_response(view) for view in service.list()])


@router.post(
    "/test-local-llm",
    response_model=ApiResponseModel[TestLocalLLMResponse],
    summary="Check the local LLM is reachable (saves nothing)",
)
async def test_local_llm(
    request: TestLocalLLMRequest,
    _admin: User = Depends(require_settings_admin),
    service: SystemSettingsService = Depends(get_system_settings_service),
) -> ApiResponse:
    result = await service.test_local_llm(base_url=request.base_url, model=request.model)
    return ApiResponse(data=TestLocalLLMResponse.model_validate(asdict(result)))


def _quota_response(limits: SettingView, overrides: SettingView) -> QuotaSettingsResponse:
    return QuotaSettingsResponse(
        limits=[
            RoleQuotaLimitResponse(role=role, **limit)
            for role, limit in sorted(limits.value.items())
        ],
        limits_version=limits.version,
        user_overrides=[
            UserQuotaOverrideResponse(
                user_id=user_id,
                quota_window=window,
                limit=override[f"{window}_tokens"],
            )
            for user_id, override in sorted(overrides.value.items())
            for window in QUOTA_WINDOWS
            if f"{window}_tokens" in override
        ],
        user_overrides_version=overrides.version,
        locked=limits.locked or overrides.locked,
    )


@router.get(
    "/quota",
    response_model=ApiResponseModel[QuotaSettingsResponse],
    summary="Get the token quota limits per role and per user",
)
async def get_quota_settings(
    _admin: User = Depends(require_settings_admin),
    service: SystemSettingsService = Depends(get_system_settings_service),
) -> ApiResponse:
    return ApiResponse(data=_quota_response(*service.quota()))


@router.put(
    "/quota",
    response_model=ApiResponseModel[QuotaSettingsResponse],
    summary="Change the token quota limits per role and per user",
)
async def update_quota_settings(
    request: UpdateQuotaSettingsRequest,
    admin: User = Depends(require_settings_admin),
    service: SystemSettingsService = Depends(get_system_settings_service),
) -> ApiResponse:
    limits, overrides = await service.update_quota(
        limits=request.limit_values(),
        limits_version=request.limits_version,
        user_overrides=request.override_values(),
        user_overrides_version=request.user_overrides_version,
        user_id=admin.id,
        request_id=get_request_context().request_id,
    )
    return ApiResponse(data=_quota_response(limits, overrides))


@router.get(
    "/{key}",
    response_model=ApiResponseModel[SystemSettingResponse],
    summary="Get one runtime setting",
)
async def get_setting(
    key: str,
    _admin: User = Depends(require_settings_admin),
    service: SystemSettingsService = Depends(get_system_settings_service),
) -> ApiResponse:
    return ApiResponse(data=_response(service.get(key)))


@router.patch(
    "/{key}",
    response_model=ApiResponseModel[SystemSettingResponse],
    summary="Change a runtime setting",
)
async def update_setting(
    key: str,
    request: UpdateSystemSettingRequest,
    admin: User = Depends(require_settings_admin),
    service: SystemSettingsService = Depends(get_system_settings_service),
) -> ApiResponse:
    view = await service.update(
        key=key,
        value=request.value,
        expected_version=request.version,
        user_id=admin.id,
        request_id=get_request_context().request_id,
    )
    return ApiResponse(data=_response(view))


@router.delete(
    "/{key}",
    response_model=ApiResponseModel[SystemSettingResponse],
    summary="Reset a runtime setting to its env/default value",
)
async def reset_setting(
    key: str,
    version: int = Query(ge=0, description="The version last read."),
    admin: User = Depends(require_settings_admin),
    service: SystemSettingsService = Depends(get_system_settings_service),
) -> ApiResponse:
    view = await service.reset(
        key=key,
        expected_version=version,
        user_id=admin.id,
        request_id=get_request_context().request_id,
    )
    return ApiResponse(data=_response(view))
