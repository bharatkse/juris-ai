"""
The audit of MCP tool calls. Needs read_audit (require_audit_reader).
Opening a call and searching by recipient take a reason, and are POSTs so
that neither it nor an address ends up in an access log.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query
from pydantic import AwareDatetime

from adapters.persistence.sqlalchemy.models.user import User
from api.dependencies.mcp_gateway import get_mcp_audit_service, require_audit_reader
from api.schemas.mcp_audit import (
    CallOutcome,
    McpCallListResponse,
    McpCallResponse,
    OpenedMcpCallResponse,
    OpenMcpCallRequest,
    SearchMcpCallsRequest,
)
from api.utilities.api_response import ApiResponse
from application.services.mcp_audit import McpAuditService
from core.constants import MAX_PAGE_SIZE
from core.dto.clients.mcp_audit import AuditedCallFilter, AuditedCallPage
from core.models.response import ApiResponseModel, PaginationModel

router = APIRouter(prefix="/admin/mcp-calls", tags=["MCP audit"])


@router.get(
    "",
    response_model=ApiResponseModel[McpCallListResponse],
    summary="Tool calls through the MCP gateway, newest first, without their content",
)
async def list_mcp_calls(
    user_id: str | None = Query(default=None, min_length=1, max_length=255),
    server: str | None = Query(default=None, min_length=1, max_length=255),
    tool: str | None = Query(default=None, min_length=1, max_length=255),
    outcome: CallOutcome | None = Query(default=None),
    since: AwareDatetime | None = Query(default=None, description="Received then or later."),
    until: AwareDatetime | None = Query(default=None, description="Received before then."),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=MAX_PAGE_SIZE),
    admin: User = Depends(require_audit_reader),
    service: McpAuditService = Depends(get_mcp_audit_service),
) -> ApiResponse:
    wanted = AuditedCallFilter(
        user_id=user_id, server=server, tool=tool, outcome=outcome, since=since, until=until
    )
    found = await service.list_calls(wanted, admin_id=admin.id, offset=offset, limit=limit)
    return ApiResponse(data=_page(found, offset=offset, limit=limit))


@router.post(
    "/search",
    response_model=ApiResponseModel[McpCallListResponse],
    summary="Calls that named a recipient, while their content is kept; recorded with its reason",
)
async def search_mcp_calls(
    body: SearchMcpCallsRequest,
    admin: User = Depends(require_audit_reader),
    service: McpAuditService = Depends(get_mcp_audit_service),
) -> ApiResponse:
    found = await service.search_calls(admin_id=admin.id, **body.model_dump())
    return ApiResponse(data=_page(found, offset=body.offset, limit=body.limit))


@router.post(
    "/{call_id}/open",
    response_model=ApiResponseModel[OpenedMcpCallResponse],
    summary="One call with its arguments and result; recorded with its reason",
)
async def open_mcp_call(
    body: OpenMcpCallRequest,
    call_id: str = Path(min_length=1, max_length=64),
    admin: User = Depends(require_audit_reader),
    service: McpAuditService = Depends(get_mcp_audit_service),
) -> ApiResponse:
    call = await service.open_call(call_id, reason=body.reason, admin_id=admin.id)
    return ApiResponse(data=OpenedMcpCallResponse.model_validate(call))


def _page(found: AuditedCallPage, *, offset: int, limit: int) -> McpCallListResponse:
    return McpCallListResponse(
        items=[McpCallResponse.model_validate(call) for call in found.items],
        pagination=PaginationModel(
            offset=offset,
            limit=limit,
            total=found.total,
            has_more=offset + limit < found.total,
        ),
    )
