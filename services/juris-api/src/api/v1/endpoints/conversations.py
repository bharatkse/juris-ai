"""
Conversation API routes.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response, status

from adapters.observability.logger import get_logger
from api.dependencies.approval import get_approval_state_service
from api.dependencies.auth import get_current_user
from api.dependencies.chat import get_message_service
from api.dependencies.conversation import get_conversation_service
from api.schemas.conversation import (
    ConversationDeletedResponse,
    ConversationListResponse,
    ConversationMessageListResponse,
    ConversationResponse,
    CreateConversationRequest,
    UnconfirmedSendResponse,
    UpdateConversationMemoryRequest,
)
from api.schemas.message import MessageResponse, approval_id_of
from api.utilities.api_response import ApiResponse
from application.services.approval_state import ApprovalStateService
from application.services.conversation import ConversationService
from application.services.message import MessageService
from core.constants import MAX_PAGE_SIZE
from core.models.response import ApiResponseModel
from core.types import ConversationId

logger = get_logger(__name__)

router = APIRouter(
    prefix="/conversations",
    tags=["Conversations"],
)


@router.post(
    "",
    response_model=ApiResponseModel[ConversationResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Create a new conversation",
)
async def create_conversation(
    request: CreateConversationRequest,
    current_user=Depends(get_current_user),
    service: ConversationService = Depends(
        get_conversation_service,
    ),
) -> ApiResponse:
    """
    Create a new conversation.
    """

    logger.info(
        "Creating conversation.",
        extra={
            "operation": "create_conversation",
            "user_id": str(current_user.id),
        },
    )

    conversation = await service.create(request=request, user_id=current_user.id)

    return ApiResponse(
        data=ConversationResponse.model_validate(
            conversation,
            from_attributes=True,
        ),
        message="Conversation created successfully.",
        status_code=status.HTTP_201_CREATED,
    )


@router.get(
    "",
    response_model=ApiResponseModel[ConversationListResponse],
    summary="List conversations",
)
async def list_conversations(
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=MAX_PAGE_SIZE),
    current_user=Depends(get_current_user),
    service: ConversationService = Depends(
        get_conversation_service,
    ),
) -> ApiResponse:
    """
    Retrieve paginated conversations for the authenticated user.
    """

    logger.info(
        "Listing conversations.",
        extra={
            "operation": "list_conversations",
            "user_id": str(current_user.id),
            "offset": offset,
            "limit": limit,
        },
    )

    conversations, total = await service.list(
        user_id=current_user.id,
        offset=offset,
        limit=limit,
    )

    return ApiResponse(
        data=ConversationListResponse(
            items=[
                ConversationResponse.model_validate(
                    conversation,
                    from_attributes=True,
                )
                for conversation in conversations
            ],
            pagination={
                "offset": offset,
                "limit": limit,
                "total": total,
                "has_more": offset + limit < total,
            },
        )
    )


@router.get(
    "/{conversation_id}",
    response_model=ApiResponseModel[ConversationResponse],
    summary="Retrieve a conversation",
)
async def get_conversation(
    conversation_id: ConversationId,
    current_user=Depends(get_current_user),
    service: ConversationService = Depends(
        get_conversation_service,
    ),
) -> ApiResponse:
    """
    Retrieve a conversation.
    """

    logger.info(
        "Retrieving conversation.",
        extra={
            "operation": "get_conversation",
            "conversation_id": str(conversation_id),
            "user_id": str(current_user.id),
        },
    )

    conversation = await service.get_or_raise(
        conversation_id=conversation_id,
        user_id=current_user.id,
    )

    return ApiResponse(
        data=ConversationResponse.model_validate(
            conversation,
            from_attributes=True,
        ),
        message="Conversation retrieved successfully.",
    )


@router.get(
    "/{conversation_id}/messages",
    response_model=ApiResponseModel[ConversationMessageListResponse],
    summary="List a conversation's messages",
)
async def list_conversation_messages(
    conversation_id: ConversationId,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=MAX_PAGE_SIZE),
    current_user=Depends(get_current_user),
    service: ConversationService = Depends(
        get_conversation_service,
    ),
    message_service: MessageService = Depends(
        get_message_service,
    ),
    approval_state_service: ApprovalStateService = Depends(
        get_approval_state_service,
    ),
) -> ApiResponse:
    """
    The messages stored in a conversation, oldest first, including an
    answer saved after an approval was decided. A message that asked for an
    approval carries the approval's current state.
    """

    logger.info(
        "Listing conversation messages.",
        extra={
            "operation": "list_conversation_messages",
            "conversation_id": str(conversation_id),
            "user_id": str(current_user.id),
            "offset": offset,
            "limit": limit,
        },
    )

    # Same ownership check as GET /conversations/{conversation_id}.
    await service.get_or_raise(
        conversation_id=conversation_id,
        user_id=current_user.id,
    )

    messages, total = await message_service.list_page(
        conversation_id=conversation_id,
        offset=offset,
        limit=limit,
    )

    approvals = await approval_state_service.for_user(
        approval_ids=[
            approval_id for message in messages if (approval_id := approval_id_of(message))
        ],
        user_id=current_user.id,
    )

    return ApiResponse(
        data=ConversationMessageListResponse(
            items=[
                MessageResponse.from_message(message, approvals=approvals) for message in messages
            ],
            pagination={
                "offset": offset,
                "limit": limit,
                "total": total,
                "has_more": offset + limit < total,
            },
        ),
    )


@router.delete(
    "/{conversation_id}",
    response_model=None,
    response_class=Response,
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        status.HTTP_200_OK: {
            "model": ApiResponseModel[ConversationDeletedResponse],
            "description": "Deleted, and an approved message may have gone out",
        }
    },
    summary="Delete a conversation",
)
async def archive_conversation(
    conversation_id: ConversationId,
    current_user=Depends(get_current_user),
    service: ConversationService = Depends(
        get_conversation_service,
    ),
) -> Response:
    """
    Delete a conversation. It is hidden at once, its running turns are stopped,
    and approvals that sent nothing are cancelled for good. Its saved agent state
    is deleted once its runs have ended; its messages are deleted after CONVERSATION_PURGE_DAYS.

    204, or 200 with ``unconfirmed_sends`` when an approved message is still
    being sent or its outcome is unknown. Such a message is never sent again.
    """

    logger.info(
        "Archiving conversation.",
        extra={
            "operation": "archive_conversation",
            "conversation_id": str(conversation_id),
            "user_id": str(current_user.id),
        },
    )

    unconfirmed = await service.archive(
        conversation_id=conversation_id,
        user_id=current_user.id,
    )

    if unconfirmed:
        return ApiResponse(
            data=ConversationDeletedResponse(
                unconfirmed_sends=[
                    UnconfirmedSendResponse.model_validate(send) for send in unconfirmed
                ]
            ),
            message="Conversation deleted.",
            status_code=status.HTTP_200_OK,
        )

    # 204 carries no body (RFC 9110 §15.3.5). This used to send a JSON
    # envelope with the 204, which no client read.
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put(
    "/{conversation_id}/memory",
    response_model=ApiResponseModel[ConversationResponse],
    summary='Turn "don\'t remember this" on or off for a conversation',
)
async def update_conversation_memory(
    conversation_id: ConversationId,
    request: UpdateConversationMemoryRequest,
    current_user=Depends(get_current_user),
    service: ConversationService = Depends(
        get_conversation_service,
    ),
) -> ApiResponse:
    """
    Stop (or resume) saving what is said in this conversation to
    long-term memory.

    Forward-only: turning it on does NOT delete facts already saved from
    earlier messages. To remove those, delete them from the memory list
    or turn memory off, which deletes everything.
    """

    conversation = await service.set_memory_disabled(
        conversation_id=conversation_id,
        user_id=current_user.id,
        disabled=request.memory_disabled,
    )

    return ApiResponse(
        data=ConversationResponse.model_validate(
            conversation,
            from_attributes=True,
        ),
        message=(
            "New messages in this conversation will not be saved to memory. "
            "Anything already saved is unchanged."
            if conversation.memory_disabled
            else "Memory is allowed again for this conversation."
        ),
    )
