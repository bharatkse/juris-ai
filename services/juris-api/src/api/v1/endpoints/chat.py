"""
Chat API routes.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import aclosing

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse, StreamingResponse

from adapters.observability.logger import get_logger
from api.dependencies.auth import get_current_user
from api.dependencies.authorization import bind_library_acl, require_generate
from api.dependencies.chat import get_chat_service
from api.dependencies.rate_limit import enforce_usage_limits
from api.exception_handlers import public_error
from api.helpers.files import build_tool_files
from api.schemas.chat import (
    PROGRESS_PHASES,
    AIResponse,
    ChatRequest,
    ChatResponse,
    ChatStreamEvent,
    ChatStreamProgressEvent,
    ChatStreamResponse,
    ConversationEventResponse,
    UsageWarning,
)
from api.schemas.message import MessageResponse
from api.utilities.api_response import ApiResponse
from api.utilities.streaming import (
    KEEPALIVE_COMMENT,
    ClosingStreamingResponse,
    encode_sse_event,
    with_keepalive,
)
from application.services.chat import ChatService
from config.settings import get_settings
from core.exceptions.base import AppError
from core.models.response import ApiResponseModel
from core.quota import QuotaStatus

logger = get_logger(__name__)

router = APIRouter(
    prefix="/chat",
    tags=["Chat"],
)


@router.post(
    "",
    response_model=ApiResponseModel[ChatResponse],
    summary="Chat with JurisAI",
    status_code=status.HTTP_200_OK,
)
async def chat(
    http_request: Request,
    chat_request: ChatRequest = Depends(ChatRequest.as_form),
    current_user=Depends(get_current_user),
    _permitted: None = Depends(require_generate),
    quota: QuotaStatus | None = Depends(enforce_usage_limits),
    _: None = Depends(bind_library_acl),
    service: ChatService = Depends(get_chat_service),
) -> ApiResponse:
    """
    Send a message to Jurisagentic.
    """

    logger.info(
        "Processing chat request.",
        extra={
            "operation": "chat",
            "conversation_id": str(chat_request.conversation_id),
            "user_id": str(current_user.id),
        },
    )

    files = await build_tool_files(
        chat_request.files,
    )

    result = await service.chat(
        user_id=current_user.id,
        conversation_id=chat_request.conversation_id,
        message=chat_request.message,
        request_id=http_request.state.context.request_id,
        files=files,
        quota=quota,
    )

    response = AIResponse(
        content=result.response.content,
        citations=result.response.citations,
        sources=result.response.sources,
        usage=result.response.usage,
        # metadata=result.response.metadata,
    )

    # ChatService always saves the assistant message on this path.
    assert result.assistant_message is not None

    return ApiResponse(
        success=True,
        status_code=status.HTTP_200_OK,
        data=ChatResponse(
            conversation_id=result.conversation.id,
            response=response,
            user_message=MessageResponse.from_message(result.user_message),
            assistant_message=MessageResponse.from_message(result.assistant_message),
            user_event=ConversationEventResponse.model_validate(
                result.user_message,
                from_attributes=True,
            ),
            assistant_event=ConversationEventResponse.model_validate(
                result.assistant_message,
                from_attributes=True,
            ),
            usage_warning=(
                UsageWarning.model_validate(result.usage_warning.to_payload())
                if result.usage_warning is not None
                else None
            ),
        ),
    )


class _EventStreamDoc(JSONResponse):
    """
    OpenAPI only: documents the route's body as text/event-stream whose
    events are ChatStreamEvent. The route returns its own StreamingResponse,
    so this class is never instantiated; a JSONResponse subclass keeps
    FastAPI from adding a conflicting `type: string` to the schema.
    """

    media_type = "text/event-stream"


@router.post(
    "/stream",
    response_model=None,
    response_class=_EventStreamDoc,
    summary="Stream chat response",
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {
            "model": ChatStreamEvent,
            "description": (
                "Server-sent events: `progress` (the turn's phase, first within 2 s), "
                "`message` (progress, answer slices, or a provisional draft), `correction` "
                "(replaces the draft), then one `complete`; or one `error` once the stream "
                "has started. Between events, a `: keep-alive` comment every "
                "CHAT_STREAM_KEEPALIVE_S seconds (default 10)."
            ),
        },
    },
)
async def stream_chat(
    http_request: Request,
    chat_request: ChatRequest = Depends(ChatRequest.as_form),
    current_user=Depends(get_current_user),
    _permitted: None = Depends(require_generate),
    quota: QuotaStatus | None = Depends(enforce_usage_limits),
    _: None = Depends(bind_library_acl),
    service: ChatService = Depends(get_chat_service),
) -> StreamingResponse:
    """
    Stream a chat response.

    Rate limits, the daily and weekly token quotas and the upload limits are checked
    before the stream starts, so they fail with a normal error
    response. Any error raised once the stream has started ends it with
    one `error` event, built like an error response's `error` object
    (api/exception_handlers.public_error()): the code and request ID,
    plus the message and details of a client error such as the request
    token quota; a server error's own text is never sent.
    """

    logger.info(
        "Starting chat stream.",
        extra={
            "operation": "stream_chat",
            "conversation_id": str(chat_request.conversation_id),
            "user_id": str(current_user.id),
        },
    )

    files = await build_tool_files(
        chat_request.files,
    )

    # Read before streaming: ChatService rolls back on failure, which
    # expires current_user, and reading an expired attribute there would
    # lazy-load outside the async context (MissingGreenlet).
    user_id = current_user.id
    request_id = str(http_request.state.context.request_id)

    keepalive_s = get_settings().app.CHAT_STREAM_KEEPALIVE_S

    async def event_generator() -> AsyncIterator[str]:
        started = time.monotonic()
        last_phase: str | None = None

        def progress_event(phase: str) -> str | None:
            # One event per phase change; the orchestrator may repeat one.
            nonlocal last_phase
            if phase == last_phase or phase not in PROGRESS_PHASES:
                return None
            last_phase = phase
            return encode_sse_event(
                ChatStreamProgressEvent(
                    phase=phase,  # checked against PROGRESS_PHASES above
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                ),
                event_name="progress",
            )

        # Before any work: the first event reaches the client at once, even
        # while the turn is opened, screened or summarized.
        first = progress_event("planning")
        if first is not None:
            yield first

        # aclosing: a client that leaves stops Starlette iterating this
        # generator, which is then closed at its yield (GeneratorExit), not
        # cancelled. `async for` doesn't close its iterator, so without it
        # the keep-alive pump, and the turn in it, ran on until teardown.
        events = with_keepalive(
            service.stream_chat(
                user_id=user_id,
                conversation_id=chat_request.conversation_id,
                message=chat_request.message,
                request_id=http_request.state.context.request_id,
                files=files,
                quota=quota,
            ),
            interval_s=keepalive_s,
        )
        try:
            async with aclosing(events):
                async for chunk in events:
                    if isinstance(chunk, str):
                        yield KEEPALIVE_COMMENT
                        continue
                    if chunk.event == "progress":
                        encoded = progress_event(str(chunk.metadata.get("phase", "")))
                        if encoded is not None:
                            yield encoded
                        continue
                    yield encode_sse_event(
                        ChatStreamResponse(
                            content=chunk.content,
                            is_final=chunk.is_final,
                            metadata=chunk.metadata,
                        ),
                        event_name=("complete" if chunk.is_final else chunk.event),
                    )

        except AppError as exc:
            logger.warning(
                "Chat stream ended with an application error.",
                extra={
                    "operation": "stream_chat",
                    "conversation_id": str(
                        chat_request.conversation_id,
                    ),
                    "user_id": str(user_id),
                    "error_code": exc.error_code,
                },
            )
            yield encode_sse_event(
                public_error(exc, request_id=request_id),
                event_name="error",
            )

        except asyncio.CancelledError:
            logger.info(
                "Client disconnected from chat stream.",
                extra={
                    "operation": "stream_chat",
                    "conversation_id": str(
                        chat_request.conversation_id,
                    ),
                    "user_id": str(user_id),
                },
            )
            raise

        except Exception as exc:
            logger.exception(
                "Chat stream failed.",
                extra={
                    "operation": "stream_chat",
                    "conversation_id": str(
                        chat_request.conversation_id,
                    ),
                    "user_id": str(user_id),
                },
            )
            # The response has started, so the error handlers can't answer
            # any more; end the stream with an error event instead of
            # cutting it off.
            yield encode_sse_event(
                public_error(exc, request_id=request_id),
                event_name="error",
            )

    return ClosingStreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            # no-transform: a proxy must not compress or rewrite the stream.
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
