"""
User memory API routes.

Self-service transparency and control over the durable facts the
assistant has saved about the authenticated user. Every route acts only
on the caller's own memories: the user id always comes from the access
token, never from the path or body.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response, status

from adapters.observability.logger import get_logger
from api.dependencies.auth import get_current_user
from api.dependencies.user_memory import get_user_memory_service
from api.schemas.memory import (
    CreateMemoryRequest,
    MemoryItemResponse,
    MemoryListResponse,
    MemorySettingsResponse,
    UpdateMemoryRequest,
    UpdateMemorySettingsRequest,
)
from api.utilities.api_response import ApiResponse
from application.services.user_memory import UserMemoryService
from core.constants import MAX_PAGE_SIZE
from core.models.response import ApiResponseModel
from core.types import UserMemoryId

logger = get_logger(__name__)

router = APIRouter(
    prefix="/memory",
    tags=["Memory"],
)


@router.get(
    "/settings",
    response_model=ApiResponseModel[MemorySettingsResponse],
    summary="Get the long-term memory setting",
)
async def get_memory_settings(
    current_user=Depends(get_current_user),
) -> ApiResponse:
    """
    Whether long-term memory is on for the authenticated user. It is off
    until the user turns it on.
    """

    return ApiResponse(
        data=MemorySettingsResponse(
            enabled=bool(current_user.memory_enabled),
            consent_updated_at=current_user.memory_consent_updated_at,
        ),
    )


@router.put(
    "/settings",
    response_model=ApiResponseModel[MemorySettingsResponse],
    summary="Turn long-term memory on or off",
)
async def update_memory_settings(
    request: UpdateMemorySettingsRequest,
    current_user=Depends(get_current_user),
    service: UserMemoryService = Depends(
        get_user_memory_service,
    ),
) -> ApiResponse:
    """
    Turn long-term memory on or off.

    Turning it OFF permanently deletes every memory saved so far, in the
    same transaction as the change. This cannot be undone.
    """

    user = await service.set_consent(
        user_id=current_user.id,
        enabled=request.enabled,
    )

    return ApiResponse(
        data=MemorySettingsResponse(
            enabled=bool(user.memory_enabled),
            consent_updated_at=user.memory_consent_updated_at,
        ),
        message=(
            "Memory turned on."
            if user.memory_enabled
            else "Memory turned off and all saved memories deleted."
        ),
    )


@router.get(
    "/items",
    response_model=ApiResponseModel[MemoryListResponse],
    summary="List saved memories",
)
async def list_memories(
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=MAX_PAGE_SIZE),
    current_user=Depends(get_current_user),
    service: UserMemoryService = Depends(
        get_user_memory_service,
    ),
) -> ApiResponse:
    """
    The authenticated user's saved memories, newest first. Memories past
    their retention window are deleted before the list is built.
    """

    memories, total = await service.list_memories(
        user_id=current_user.id,
        limit=limit,
        offset=offset,
    )

    return ApiResponse(
        data=MemoryListResponse(
            items=[
                MemoryItemResponse.model_validate(
                    memory,
                    from_attributes=True,
                )
                for memory in memories
            ],
            pagination={
                "offset": offset,
                "limit": limit,
                "total": total,
                "has_more": offset + limit < total,
            },
        ),
    )


@router.post(
    "/items",
    response_model=ApiResponseModel[MemoryItemResponse],
    status_code=status.HTTP_201_CREATED,
    responses={
        status.HTTP_200_OK: {
            "model": ApiResponseModel[MemoryItemResponse],
            "description": "You already had this memory: it was refreshed, not duplicated.",
        },
    },
    summary="Save a memory",
)
async def create_memory(
    request: CreateMemoryRequest,
    current_user=Depends(get_current_user),
    service: UserMemoryService = Depends(
        get_user_memory_service,
    ),
) -> ApiResponse:
    """
    Save a memory the authenticated user wrote. 201 when it is new; 200
    with the existing memory when the user already had the same text.

    Needs memory on (409 `MEMORY_DISABLED`). Content goes through the same
    length check and PII guard as memories the assistant saves (422).
    """

    memory, created = await service.create_memory(
        user_id=current_user.id,
        content=request.content,
        kind=request.kind,
    )

    return ApiResponse(
        data=MemoryItemResponse.model_validate(
            memory,
            from_attributes=True,
        ),
        status_code=(status.HTTP_201_CREATED if created else status.HTTP_200_OK),
        message="Memory saved." if created else "You already had this memory.",
    )


@router.delete(
    "/items",
    response_model=None,
    response_class=Response,
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete all saved memories",
)
async def delete_all_memories(
    current_user=Depends(get_current_user),
    service: UserMemoryService = Depends(
        get_user_memory_service,
    ),
) -> Response:
    """
    Permanently delete every memory the authenticated user has, in one
    transaction. The memory setting is left as it is. Works with memory
    off too.
    """

    await service.delete_all(
        user_id=current_user.id,
    )

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/items/{memory_id}",
    response_model=ApiResponseModel[MemoryItemResponse],
    summary="Retrieve a saved memory",
)
async def get_memory(
    memory_id: UserMemoryId,
    current_user=Depends(get_current_user),
    service: UserMemoryService = Depends(
        get_user_memory_service,
    ),
) -> ApiResponse:
    """
    One of the authenticated user's saved memories. Another user's id,
    an expired memory and a replaced memory are all simply "not found".
    """

    memory = await service.get_memory(
        user_id=current_user.id,
        memory_id=memory_id,
    )

    return ApiResponse(
        data=MemoryItemResponse.model_validate(
            memory,
            from_attributes=True,
        ),
    )


@router.patch(
    "/items/{memory_id}",
    response_model=ApiResponseModel[MemoryItemResponse],
    summary="Edit a saved memory",
)
async def update_memory(
    memory_id: UserMemoryId,
    request: UpdateMemoryRequest,
    current_user=Depends(get_current_user),
    service: UserMemoryService = Depends(
        get_user_memory_service,
    ),
) -> ApiResponse:
    """
    Change the text and/or kind of one of the authenticated user's saved
    memories. Another user's id, an expired memory and a replaced memory
    are all simply "not found".

    Needs memory on (409 `MEMORY_DISABLED`). New text goes through the
    same checks as a new memory (422); text matching another of your
    memories is 409 `MEMORY_DUPLICATE`.
    """

    memory = await service.edit_memory(
        user_id=current_user.id,
        memory_id=memory_id,
        content=request.content,
        kind=request.kind,
    )

    return ApiResponse(
        data=MemoryItemResponse.model_validate(
            memory,
            from_attributes=True,
        ),
        message="Memory updated.",
    )


@router.delete(
    "/items/{memory_id}",
    response_model=None,
    response_class=Response,
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a saved memory",
)
async def delete_memory(
    memory_id: UserMemoryId,
    current_user=Depends(get_current_user),
    service: UserMemoryService = Depends(
        get_user_memory_service,
    ),
) -> Response:
    """
    Permanently delete one of the authenticated user's saved memories.
    Works with memory off too.
    """

    await service.delete_memory(
        user_id=current_user.id,
        memory_id=memory_id,
    )

    return Response(status_code=status.HTTP_204_NO_CONTENT)
