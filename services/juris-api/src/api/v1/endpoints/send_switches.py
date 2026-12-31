"""
The send switches of the MCP gateway. Needs manage_sends (require_sends_manager).
A change takes a reason, which the gateway records with who and when.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from adapters.persistence.sqlalchemy.models.user import User
from api.dependencies.mcp_gateway import get_send_switches_service, require_sends_manager
from api.schemas.send_switches import ChangeSendSwitchRequest, SendSwitchesResponse
from api.utilities.api_response import ApiResponse
from application.services.send_switches import SendSwitchesService
from core.models.response import ApiResponseModel

router = APIRouter(prefix="/admin/send-switches", tags=["Send switches"])


@router.get(
    "",
    response_model=ApiResponseModel[SendSwitchesResponse],
    summary="Which sends are switched off, and how many still run",
)
async def get_send_switches(
    admin: User = Depends(require_sends_manager),
    service: SendSwitchesService = Depends(get_send_switches_service),
) -> ApiResponse:
    state = await service.state(admin_id=admin.id)
    return ApiResponse(data=SendSwitchesResponse.model_validate(state))


@router.post(
    "",
    response_model=ApiResponseModel[SendSwitchesResponse],
    summary="Switch all sends, a server's or a tool's off or on; recorded with its reason",
)
async def change_send_switch(
    body: ChangeSendSwitchRequest,
    admin: User = Depends(require_sends_manager),
    service: SendSwitchesService = Depends(get_send_switches_service),
) -> ApiResponse:
    state = await service.change(admin_id=admin.id, **body.model_dump())
    return ApiResponse(data=SendSwitchesResponse.model_validate(state))
