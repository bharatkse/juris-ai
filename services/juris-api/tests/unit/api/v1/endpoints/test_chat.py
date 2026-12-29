"""
Unit tests for chat API endpoints.
"""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import status
from fastapi.responses import StreamingResponse

from api.dependencies.authorization import bind_library_acl
from api.exception_handlers import GENERIC_ERROR_MESSAGE
from api.schemas.chat import ChatStreamResponse, ConversationEventResponse
from api.utilities.api_response import ApiResponse
from api.v1.endpoints.chat import chat, stream_chat
from application.authorization.service import AuthorizationService
from core.constants import ERROR_INTERNAL_SERVER_ERROR
from core.exceptions.base import AppError
from core.exceptions.client import ClientProviderError
from core.exceptions.execution import ExecutionTimeoutError
from core.request_context import bind_request_context
from tests.builders.api.schemas import build_chat_request
from tests.builders.application.chat import (
    build_chat_result,
    build_chat_stream_chunk,
)
from tests.unit.helpers.identifiers import unknown_user_id
from tests.unit.helpers.request import build_http_request


def _build_authorization_service() -> MagicMock:
    """
    Build an authorization service with a resolved document ACL.
    """

    authorization_service = MagicMock(
        spec=AuthorizationService,
    )

    authorization_service.get_allowed_library_ids.return_value = {
        "document-1",
        "document-2",
    }

    return authorization_service


async def _bind_test_acl(
    *,
    http_request,
    chat_request,
    current_user,
) -> MagicMock:
    """
    Bind request context and resolve the document ACL.

    Direct endpoint function calls bypass FastAPI's dependency injection,
    so the ACL dependency must be executed explicitly in unit tests.
    """

    authorization_service = _build_authorization_service()

    bind_request_context(
        request_id=http_request.state.context.request_id,
        conversation_id=str(chat_request.conversation_id),
    ).__enter__()

    await bind_library_acl(
        current_user=current_user,
        authorization_service=authorization_service,
    )

    return authorization_service


# def test_chat_route_binds_document_acl() -> None:
#     """
#     It should require ACL resolution before the chat route can run.
#     """

#     route = next(route for route in router.routes if getattr(route, "path", None) == "/chat")

#     stream_route = next(
#         route for route in router.routes if getattr(route, "path", None) == "/chat/stream"
#     )

#     route_dependencies = {dependency.call for dependency in route.dependent.dependencies}  # noqa: C416

#     stream_route_dependencies = {
#         dependency.call for dependency in stream_route.dependent.dependencies
#     }  # noqa: C416
#     assert bind_library_acl in route_dependencies
#     assert bind_library_acl in stream_route_dependencies


@pytest.mark.asyncio
@patch(
    "api.v1.endpoints.chat.ConversationEventResponse.model_validate",
    wraps=ConversationEventResponse.model_validate,
)
async def test_chat(
    mock_model_validate: MagicMock,
) -> None:
    """
    It should return a chat response.
    """

    result = build_chat_result()
    request = build_chat_request()

    current_user = MagicMock()
    current_user.id = result.conversation.user_id

    service = MagicMock()
    service.chat = AsyncMock(
        return_value=result,
    )

    http_request = build_http_request()

    authorization_service = _build_authorization_service()

    with bind_request_context(
        request_id=http_request.state.context.request_id,
        conversation_id=str(request.conversation_id),
    ):
        await bind_library_acl(
            current_user=current_user,
            authorization_service=authorization_service,
        )

        response = await chat(
            http_request=http_request,
            chat_request=request,
            current_user=current_user,
            service=service,
            quota=None,
        )

    assert isinstance(
        response,
        ApiResponse,
    )

    assert response.status_code == status.HTTP_200_OK

    service.chat.assert_awaited_once_with(
        user_id=current_user.id,
        conversation_id=request.conversation_id,
        message=request.message,
        request_id=http_request.state.context.request_id,
        files=(),
        quota=None,
    )

    authorization_service.get_allowed_library_ids.assert_called_once_with(
        user_id=current_user.id,
    )

    assert mock_model_validate.call_count == 2

    mock_model_validate.assert_any_call(
        result.user_message,
        from_attributes=True,
    )

    mock_model_validate.assert_any_call(
        result.assistant_message,
        from_attributes=True,
    )


@pytest.mark.asyncio
async def test_stream_chat_returns_streaming_response() -> None:
    """
    It should return a streaming response.
    """

    request = build_chat_request()

    current_user = MagicMock()
    current_user.id = "user_test"

    async def stream():
        yield build_chat_stream_chunk()

    service = MagicMock()
    service.stream_chat.return_value = stream()

    http_request = build_http_request()

    authorization_service = _build_authorization_service()

    with bind_request_context(
        request_id=http_request.state.context.request_id,
        conversation_id=str(request.conversation_id),
    ):
        await bind_library_acl(
            current_user=current_user,
            authorization_service=authorization_service,
        )

        response = await stream_chat(
            http_request=http_request,
            chat_request=request,
            current_user=current_user,
            service=service,
            quota=None,
        )

    assert isinstance(
        response,
        StreamingResponse,
    )

    assert response.media_type == "text/event-stream"

    assert response.headers["Cache-Control"] == "no-cache, no-transform"
    assert response.headers["Connection"] == "keep-alive"
    assert response.headers["X-Accel-Buffering"] == "no"

    authorization_service.get_allowed_library_ids.assert_called_once_with(
        user_id=current_user.id,
    )


@pytest.mark.asyncio
@patch("api.v1.endpoints.chat.encode_sse_event")
async def test_stream_chat_streams_events(
    mock_encode_sse_event: MagicMock,
) -> None:
    """
    It should encode streamed chat chunks as SSE events.
    """

    request = build_chat_request()

    current_user = MagicMock()
    current_user.id = "user_test"

    chunk = build_chat_stream_chunk()

    async def stream():
        yield chunk

    service = MagicMock()
    service.stream_chat.return_value = stream()

    http_request = build_http_request()

    mock_encode_sse_event.return_value = "data: test\n\n"

    authorization_service = _build_authorization_service()

    with bind_request_context(
        request_id=http_request.state.context.request_id,
        conversation_id=str(request.conversation_id),
    ):
        await bind_library_acl(
            current_user=current_user,
            authorization_service=authorization_service,
        )

        response = await stream_chat(
            http_request=http_request,
            chat_request=request,
            current_user=current_user,
            service=service,
            quota=None,
        )

        body = []

        async for item in response.body_iterator:
            body.append(item)

    # The progress event the stream opens with, then the chunk.
    assert body == ["data: test\n\n", "data: test\n\n"]

    service.stream_chat.assert_called_once_with(
        user_id=current_user.id,
        conversation_id=request.conversation_id,
        message=request.message,
        request_id=http_request.state.context.request_id,
        files=(),
        quota=None,
    )

    authorization_service.get_allowed_library_ids.assert_called_once_with(
        user_id=current_user.id,
    )

    assert mock_encode_sse_event.call_count == 2
    assert mock_encode_sse_event.call_args_list[0].kwargs == {"event_name": "progress"}

    event = mock_encode_sse_event.call_args.args[0]

    assert isinstance(
        event,
        ChatStreamResponse,
    )

    assert event.content == chunk.content
    assert event.is_final == chunk.is_final
    assert event.metadata == chunk.metadata


@pytest.mark.asyncio
@patch("api.v1.endpoints.chat.logger")
async def test_stream_chat_propagates_cancelled_error(
    mock_logger: MagicMock,
) -> None:
    """
    It should log and propagate client disconnects.
    """

    request = build_chat_request()

    current_user = MagicMock()
    current_user.id = unknown_user_id()

    async def stream():
        raise asyncio.CancelledError
        yield

    service = MagicMock()
    service.stream_chat.return_value = stream()

    http_request = build_http_request()

    authorization_service = _build_authorization_service()

    with bind_request_context(
        request_id=http_request.state.context.request_id,
        conversation_id=str(request.conversation_id),
    ):
        await bind_library_acl(
            current_user=current_user,
            authorization_service=authorization_service,
        )

        response = await stream_chat(
            http_request=http_request,
            chat_request=request,
            current_user=current_user,
            service=service,
            quota=None,
        )

        with pytest.raises(
            asyncio.CancelledError,
        ):
            async for _ in response.body_iterator:
                pass

    authorization_service.get_allowed_library_ids.assert_called_once_with(
        user_id=current_user.id,
    )

    mock_logger.info.assert_any_call(
        "Client disconnected from chat stream.",
        extra={
            "operation": "stream_chat",
            "conversation_id": str(request.conversation_id),
            "user_id": str(current_user.id),
        },
    )


# ---------------------------------------------------------------------------
# The stream's error event (Phase 4, P4-EL): any failure after the stream
# starts ends it with one `error` event carrying the request ID. A server
# error's own text and details never reach the client; a client error
# (e.g. the request token quota) keeps its message.
# ---------------------------------------------------------------------------

STREAM_INTERNAL_TEXT = "asyncpg.exceptions.InvalidPasswordError: password authentication failed"


async def _stream_events(error: BaseException) -> tuple[list[str], str]:
    request = build_chat_request()

    current_user = MagicMock()
    current_user.id = unknown_user_id()

    async def stream():
        yield build_chat_stream_chunk()
        raise error

    service = MagicMock()
    service.stream_chat.return_value = stream()

    http_request = build_http_request()

    with bind_request_context(
        request_id=http_request.state.context.request_id,
        conversation_id=str(request.conversation_id),
    ):
        await bind_library_acl(
            current_user=current_user,
            authorization_service=_build_authorization_service(),
        )

        response = await stream_chat(
            http_request=http_request,
            chat_request=request,
            current_user=current_user,
            service=service,
            quota=None,
        )

        events = [item async for item in response.body_iterator]

    return events, http_request.state.context.request_id


def _error_event(events: list[str]) -> dict:
    last = events[-1]
    assert last.startswith("event: error\n"), last
    data = next(line for line in last.splitlines() if line.startswith("data: "))
    return json.loads(data.removeprefix("data: "))


@pytest.mark.asyncio
@patch("api.v1.endpoints.chat.logger")
async def test_an_unexpected_failure_ends_the_stream_with_a_generic_error_event(
    mock_logger: MagicMock,
) -> None:
    events, request_id = await _stream_events(RuntimeError(STREAM_INTERNAL_TEXT))

    error = _error_event(events)
    assert error["code"] == ERROR_INTERNAL_SERVER_ERROR
    assert error["message"] == GENERIC_ERROR_MESSAGE
    assert error["request_id"] == request_id
    assert "password" not in events[-1]
    mock_logger.exception.assert_called_once()


@pytest.mark.asyncio
@patch("api.v1.endpoints.chat.logger")
async def test_a_server_side_application_error_hides_its_text_in_the_stream(
    mock_logger: MagicMock,
) -> None:
    events, request_id = await _stream_events(ClientProviderError(STREAM_INTERNAL_TEXT))

    error = _error_event(events)
    assert error["code"] == "CLIENT_PROVIDER_ERROR"
    assert error["message"] == GENERIC_ERROR_MESSAGE
    assert error["request_id"] == request_id
    assert "password" not in events[-1]


@pytest.mark.asyncio
@patch("api.v1.endpoints.chat.logger")
async def test_a_client_side_application_error_keeps_its_message_in_the_stream(
    mock_logger: MagicMock,
) -> None:
    quota = AppError(
        message="This request needs more than the 100000 tokens one request may use.",
        status_code=413,
        error_code="REQUEST_TOKEN_QUOTA_EXCEEDED",
    )

    events, request_id = await _stream_events(quota)

    error = _error_event(events)
    assert error["code"] == "REQUEST_TOKEN_QUOTA_EXCEEDED"
    assert error["message"] == quota.message
    assert error["request_id"] == request_id


# ---------------------------------------------------------------------------
# Progress events and the keep-alive (JA-125): the stream opens with a
# `progress` event before any work, sends one per phase change with the
# milliseconds since it opened, and an SSE comment after each quiet
# CHAT_STREAM_KEEPALIVE_S; a turn past its deadline ends with one error.
# ---------------------------------------------------------------------------


async def _stream_body(stream_factory, *, keepalive_s: float = 10.0) -> list[str]:
    request = build_chat_request()

    current_user = MagicMock()
    current_user.id = unknown_user_id()

    service = MagicMock()
    service.stream_chat.return_value = stream_factory()

    http_request = build_http_request()
    settings = MagicMock()
    settings.app.CHAT_STREAM_KEEPALIVE_S = keepalive_s

    with (
        patch("api.v1.endpoints.chat.get_settings", return_value=settings),
        bind_request_context(
            request_id=http_request.state.context.request_id,
            conversation_id=str(request.conversation_id),
        ),
    ):
        await bind_library_acl(
            current_user=current_user,
            authorization_service=_build_authorization_service(),
        )

        response = await stream_chat(
            http_request=http_request,
            chat_request=request,
            current_user=current_user,
            service=service,
            quota=None,
        )

        return [item async for item in response.body_iterator]


def _event(item: str) -> tuple[str, dict]:
    lines = item.splitlines()
    name = lines[0].removeprefix("event: ")
    data = next(line for line in lines if line.startswith("data: "))
    return name, json.loads(data.removeprefix("data: "))


def _progress_chunk(phase: str):
    return build_chat_stream_chunk(content="", event="progress", metadata={"phase": phase})


@pytest.mark.asyncio
async def test_the_stream_opens_with_a_progress_event_before_any_work() -> None:
    reached = asyncio.Event()

    async def stream():
        reached.set()
        yield build_chat_stream_chunk(is_final=True, content="")

    body = await _stream_body(stream)

    name, data = _event(body[0])
    assert name == "progress"
    assert data["phase"] == "planning"
    assert 0 <= data["elapsed_ms"] < 2000
    assert reached.is_set()


@pytest.mark.asyncio
async def test_progress_events_are_sent_once_per_phase_with_elapsed_time() -> None:
    async def stream():
        yield _progress_chunk("planning")  # repeats the opening event
        yield _progress_chunk("drafting")
        await asyncio.sleep(0.02)
        yield _progress_chunk("drafting")
        yield _progress_chunk("reviewing")
        yield _progress_chunk("not-a-phase")
        yield build_chat_stream_chunk(content="Answer.")

    body = await _stream_body(stream)

    events = [_event(item) for item in body]
    progress = [data for name, data in events if name == "progress"]
    assert [data["phase"] for data in progress] == ["planning", "drafting", "reviewing"]
    assert progress[2]["elapsed_ms"] >= 20
    assert set(progress[0]) == {"phase", "elapsed_ms"}
    assert events[-1][0] == "message"


@pytest.mark.asyncio
async def test_a_quiet_turn_gets_keep_alive_comments_between_events() -> None:
    async def stream():
        yield _progress_chunk("drafting")
        await asyncio.sleep(0.35)
        yield build_chat_stream_chunk(content="Answer.")

    body = await _stream_body(stream, keepalive_s=0.1)

    comments = [item for item in body if item.startswith(":")]
    assert comments and set(comments) == {": keep-alive\n\n"}
    assert 2 <= len(comments) <= 4
    assert body[-1].startswith("event: message")


@pytest.mark.asyncio
@patch("api.v1.endpoints.chat.logger")
async def test_a_turn_past_its_deadline_ends_with_exactly_one_error_event(
    mock_logger: MagicMock,
) -> None:
    async def stream():
        yield _progress_chunk("drafting")
        await asyncio.sleep(0.15)
        raise ExecutionTimeoutError(timeout_seconds=90)

    body = await _stream_body(stream, keepalive_s=0.05)

    errors = [item for item in body if item.startswith("event: error")]
    assert len(errors) == 1
    assert body[-1] == errors[0]
    error = _error_event(body)
    assert error["code"] == "EXECUTION_TIMEOUT"
    assert "90-second limit" in error["message"]
