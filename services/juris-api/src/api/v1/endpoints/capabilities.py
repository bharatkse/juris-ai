"""
GET /capabilities: what this deployment can do for the current user, so
the web client can hide features that aren't available (RAG off, memory)
instead of showing errors. Read-only, no secrets.
"""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Depends

from adapters.persistence.sqlalchemy.models.user import User
from api.dependencies.auth import get_current_user
from api.dependencies.system_settings import get_capabilities_service
from api.schemas.system_settings import CapabilitiesResponse
from api.utilities.api_response import ApiResponse
from application.services.capabilities import CapabilitiesService
from core.models.response import ApiResponseModel

router = APIRouter(
    prefix="/capabilities",
    tags=["Capabilities"],
)


@router.get(
    "",
    response_model=ApiResponseModel[CapabilitiesResponse],
    summary="Deployment capabilities for the current user",
)
async def get_capabilities(
    current_user: User = Depends(get_current_user),
    service: CapabilitiesService = Depends(get_capabilities_service),
) -> ApiResponse:
    capabilities = await service.for_user(user_id=current_user.id)
    return ApiResponse(data=CapabilitiesResponse.model_validate(asdict(capabilities)))
