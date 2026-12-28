"""
Health API routes.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status

from adapters.observability.logger import get_logger
from adapters.observability.metrics import metrics
from api.dependencies.context import get_request_context
from api.dependencies.mcp_gateway import get_gateway_status
from api.schemas.health import HealthResponse
from api.utilities.api_response import ApiResponse
from config.settings import get_settings
from core.models.response import ApiResponseModel
from core.request_context import RequestContext

logger = get_logger(__name__)

settings = get_settings()

router = APIRouter(
    prefix="/health",
    tags=["Health"],
)


@router.get(
    "",
    response_model=ApiResponseModel[HealthResponse],
    summary="Health check endpoint",
    status_code=status.HTTP_200_OK,
)
async def health(
    context: RequestContext = Depends(
        get_request_context,
    ),
    mcp_gateway: dict[str, str] | None = Depends(get_gateway_status),
) -> ApiResponse:
    """
    Return the application health status.
    """

    metrics.health_checks.add(1)

    logger.info(
        "Health check requested.",
        extra={
            "operation": "health_check",
        },
    )

    return ApiResponse(
        success=True,
        status_code=status.HTTP_200_OK,
        data={
            "status": "healthy",
            "service": settings.app.APP_NAME,
            "version": settings.app.APP_VERSION,
            "environment": settings.app.ENVIRONMENT,
            **({"mcp_gateway": mcp_gateway} if mcp_gateway is not None else {}),
        },
        metadata=context.to_metadata(),
    )
