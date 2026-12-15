"""
Token usage: a user's own meters and today's queries (GET /me/usage), and
the admin views (manage_settings): per-user totals in a quota window, one
query's LLM calls, and a manual reset of a user's current windows. Counts
only, never prompt or answer text.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query

from adapters.persistence.sqlalchemy.models.user import User
from api.dependencies.auth import get_current_user
from api.dependencies.system_settings import require_settings_admin
from api.dependencies.token_usage import (
    get_token_quota_reset_service,
    get_token_usage_report_service,
)
from api.schemas.token_usage import (
    LLMCallTokenUsageListResponse,
    LLMCallTokenUsageResponse,
    MyTokenUsageResponse,
    QueryTokenUsageResponse,
    QuotaMeterResponse,
    QuotaResetResponse,
    QuotaResetWindow,
    QuotaWindowName,
    QuotaWindowResetResponse,
    UserTokenTotalListResponse,
    UserTokenTotalResponse,
)
from api.utilities.api_response import ApiResponse
from application.services.token_quota_reset import TokenQuotaResetService
from application.services.token_usage_report import TokenUsageReportService
from core.constants import MAX_PAGE_SIZE
from core.models.response import ApiResponseModel
from core.quota import QUOTA_WINDOWS, QuotaWindowStatus
from core.request_context import get_request_context

router = APIRouter(tags=["Token usage"])


def _meter(status: QuotaWindowStatus) -> QuotaMeterResponse:
    return QuotaMeterResponse(used=status.used, limit=status.limit, resets_at=status.resets_at)


def _pagination(*, offset: int, limit: int, total: int) -> dict[str, int | bool]:
    return {"offset": offset, "limit": limit, "total": total, "has_more": offset + limit < total}


@router.get(
    "/me/usage",
    response_model=ApiResponseModel[MyTokenUsageResponse],
    summary="My token usage: today, this week, and today's queries",
)
async def my_token_usage(
    current_user: User = Depends(get_current_user),
    service: TokenUsageReportService = Depends(get_token_usage_report_service),
) -> ApiResponse:
    usage = await service.my_usage(user_id=current_user.id, role=current_user.role)
    return ApiResponse(
        data=MyTokenUsageResponse(
            daily=_meter(usage.quota.daily),
            weekly=_meter(usage.quota.weekly),
            today_queries=[
                QueryTokenUsageResponse(
                    request_id=query.request_id,
                    conversation_id=query.conversation_id,
                    total_tokens=query.total_tokens,
                    quota_tokens=query.quota_tokens,
                    own_key_tokens=query.own_key_tokens,
                    by_model=query.by_model,
                    created_at=query.created_at,
                )
                for query in usage.today_queries
            ],
            today_query_count=usage.today_query_count,
        )
    )


@router.get(
    "/admin/usage/users",
    response_model=ApiResponseModel[UserTokenTotalListResponse],
    summary="Per-user token totals in a quota window, most used first",
)
async def users_token_usage(
    quota_window: QuotaWindowName = Query(default="daily"),
    date_: date | None = Query(
        default=None,
        alias="date",
        description="A day in the window (quota time zone); default today.",
    ),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=MAX_PAGE_SIZE),
    _admin: User = Depends(require_settings_admin),
    service: TokenUsageReportService = Depends(get_token_usage_report_service),
) -> ApiResponse:
    start, totals, total = await service.users(
        window=quota_window, day=date_, offset=offset, limit=limit
    )
    return ApiResponse(
        data=UserTokenTotalListResponse(
            items=[
                UserTokenTotalResponse(
                    user_id=item.user_id,
                    email=item.email,
                    role=item.role,
                    quota_window=quota_window,
                    window_start=start,
                    tokens_used=item.tokens_used,
                    limit=item.limit,
                )
                for item in totals
            ],
            pagination=_pagination(offset=offset, limit=limit, total=total),
        )
    )


@router.get(
    "/admin/usage/queries/{request_id}",
    response_model=ApiResponseModel[LLMCallTokenUsageListResponse],
    summary="One query's LLM calls and their tokens",
)
async def query_token_usage(
    request_id: str,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=MAX_PAGE_SIZE),
    _admin: User = Depends(require_settings_admin),
    service: TokenUsageReportService = Depends(get_token_usage_report_service),
) -> ApiResponse:
    calls, total = await service.query_calls(request_id=request_id, offset=offset, limit=limit)
    return ApiResponse(
        data=LLMCallTokenUsageListResponse(
            items=[LLMCallTokenUsageResponse.model_validate(call) for call in calls],
            pagination=_pagination(offset=offset, limit=limit, total=total),
        )
    )


@router.post(
    "/admin/usage/users/{user_id}/reset",
    response_model=ApiResponseModel[QuotaResetResponse],
    summary="Reset a user's current daily and/or weekly token usage to 0",
)
async def reset_user_token_usage(
    user_id: str,
    quota_window: QuotaResetWindow = Query(),
    admin: User = Depends(require_settings_admin),
    service: TokenQuotaResetService = Depends(get_token_quota_reset_service),
) -> ApiResponse:
    resets = await service.reset(
        user_id=user_id,
        windows=QUOTA_WINDOWS if quota_window == "both" else (quota_window,),
        actor_id=admin.id,
        request_id=get_request_context().request_id,
    )
    return ApiResponse(
        data=QuotaResetResponse(
            user_id=user_id,
            windows=[
                QuotaWindowResetResponse(
                    quota_window=reset.window,
                    window_start=reset.window_start,
                    tokens_cleared=reset.tokens_cleared,
                )
                for reset in resets
            ],
        )
    )
