"""
ChatService with chat.turn_lifecycle on (messages-design §4.2): open the
turn (commit #1), finalize it (commit #2), and mark a failed or abandoned
turn failed/cancelled on a session of its own.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from application.services.chat import ChatService
from application.services.internal_dto.stream import ChatStreamChunkDTO
from core.enums import MessageRoleEnum, MessageStatusEnum
from core.exceptions.rate_limit import RequestTokenQuotaExceededError
from core.runtime_config import RuntimeConfig, runtime_config_scope
from tests.builders.agentic.orchestrator import build_orchestrator_response
from tests.unit.factories.conversation import ConversationFactory
from tests.unit.factories.message import MessageFactory

QUESTION = "What does Article 21 protect?"
ANSWER = "Article 21 protects life and personal liberty."


@pytest.fixture(autouse=True)
def _turn_lifecycle_on():
    with runtime_config_scope(RuntimeConfig(chat_turn_lifecycle=True)):
        yield


class _Turn:
    """The mocks of one turn, with the calls recorded in order."""

    def __init__(
        self,
        chat_service: ChatService,
        mock_conversation_service: MagicMock,
        mock_message_service: MagicMock,
        mock_conversation_summarization_service: MagicMock,
        mock_compliance_log_service: MagicMock,
    ) -> None:
        self.conversation = ConversationFactory.build()
        self.user = MessageFactory.build(
            conversation_id=self.conversation.id,
            role=MessageRoleEnum.USER,
            content=QUESTION,
        )
        self.assistant = MessageFactory.build(
            conversation_id=self.conversation.id,
            request_id=self.user.request_id,
            parent_message_id=self.user.id,
            role=MessageRoleEnum.ASSISTANT,
            content="",
            status=MessageStatusEnum.STREAMING.value,
        )
        self.response = build_orchestrator_response(
            conversation_id=self.conversation.id,
            content=ANSWER,
        )
        self.calls: list[str] = []

        def record(name: str, result=None):
            async def call(*_args, **_kwargs):
                self.calls.append(name)
                return result

            return AsyncMock(side_effect=call)

        mock_conversation_service.get_or_raise = AsyncMock(return_value=self.conversation)
        mock_message_service.open_turn = record("open_turn", (self.user, self.assistant))
        mock_message_service.finalize = record("finalize", self.assistant)
        mock_message_service.mark_failed = record("mark_failed")
        mock_message_service.list_for_context = AsyncMock(return_value=[self.user])
        mock_message_service.list = AsyncMock(return_value=[])
        mock_conversation_summarization_service.ensure_summarized = AsyncMock(
            side_effect=lambda *, conversation, turn_lifecycle: conversation
        )
        mock_compliance_log_service.record_request_received = record("request_received")
        mock_compliance_log_service.record_response_returned = record("response_returned")
        chat_service.commit = record("commit")
        chat_service.rollback = record("rollback")
        self.service = chat_service
        self.messages = mock_message_service


@pytest.fixture
def turn(
    chat_service: ChatService,
    mock_conversation_service: MagicMock,
    mock_message_service: MagicMock,
    mock_conversation_summarization_service: MagicMock,
    mock_compliance_log_service: MagicMock,
) -> _Turn:
    return _Turn(
        chat_service,
        mock_conversation_service,
        mock_message_service,
        mock_conversation_summarization_service,
        mock_compliance_log_service,
    )


async def _chat(turn: _Turn):
    return await turn.service.chat(
        user_id=turn.conversation.user_id,
        conversation_id=turn.conversation.id,
        message=QUESTION,
        request_id=turn.user.request_id,
    )


def _stream(turn: _Turn):
    return turn.service.stream_chat(
        user_id=turn.conversation.user_id,
        conversation_id=turn.conversation.id,
        message=QUESTION,
        request_id=turn.user.request_id,
    )


def _orchestrator_stream(chunks: list, *, error: BaseException | None = None):
    async def stream(**_kwargs):
        for chunk in chunks:
            yield chunk
        if error is not None:
            raise error

    return stream


def _slice(text: str) -> ChatStreamChunkDTO:
    return ChatStreamChunkDTO(content=text, metadata={"status": "streaming", "mode": "delta"})


def _progress() -> ChatStreamChunkDTO:
    return ChatStreamChunkDTO(metadata={"status": "working", "phase": "planning"})


# ----------------------------------------------------------------- chat()


@pytest.mark.asyncio
async def test_chat_opens_then_finalizes_the_turn_in_two_commits(
    turn: _Turn,
    mock_orchestrator: MagicMock,
    mock_conversation_summarization_service: MagicMock,
) -> None:
    async def handle(**_kwargs):
        turn.calls.append("handle")
        return turn.response

    mock_orchestrator.handle = AsyncMock(side_effect=handle)

    result = await _chat(turn)

    assert turn.calls == [
        "open_turn",
        "request_received",
        "commit",
        "handle",
        "finalize",
        "response_returned",
        "commit",
    ]
    turn.messages.finalize.assert_awaited_once()
    finalize = turn.messages.finalize.await_args.kwargs
    assert finalize["message"] is turn.assistant
    assert finalize["content"] == ANSWER
    assert result.assistant_message is turn.assistant
    # History comes from the context read, with summarization filtered too.
    turn.messages.list_for_context.assert_awaited_once()
    turn.messages.list.assert_not_awaited()
    assert (
        mock_conversation_summarization_service.ensure_summarized.await_args.kwargs[
            "turn_lifecycle"
        ]
        is True
    )


@pytest.mark.asyncio
async def test_chat_failure_keeps_the_question_and_marks_the_turn_failed(
    turn: _Turn,
    mock_orchestrator: MagicMock,
) -> None:
    mock_orchestrator.handle = AsyncMock(
        side_effect=RequestTokenQuotaExceededError(quota=10, used=5, requested=20)
    )

    with pytest.raises(RequestTokenQuotaExceededError):
        await _chat(turn)

    assert turn.calls[:3] == ["open_turn", "request_received", "commit"]
    assert turn.calls[3:] == ["rollback", "mark_failed"]
    turn.messages.mark_failed.assert_awaited_once_with(
        message_id=turn.assistant.id,
        status=MessageStatusEnum.FAILED,
        error_code="REQUEST_TOKEN_QUOTA_EXCEEDED",
    )
    turn.messages.finalize.assert_not_awaited()


@pytest.mark.asyncio
async def test_chat_failure_that_is_not_an_app_error_stores_the_generic_code(
    turn: _Turn,
    mock_orchestrator: MagicMock,
) -> None:
    mock_orchestrator.handle = AsyncMock(side_effect=RuntimeError("secret internals"))

    with pytest.raises(RuntimeError):
        await _chat(turn)

    turn.messages.mark_failed.assert_awaited_once_with(
        message_id=turn.assistant.id,
        status=MessageStatusEnum.FAILED,
        error_code="INTERNAL_SERVER_ERROR",
    )


@pytest.mark.asyncio
async def test_chat_cancelled_marks_the_turn_cancelled(
    turn: _Turn,
    mock_orchestrator: MagicMock,
) -> None:
    mock_orchestrator.handle = AsyncMock(side_effect=asyncio.CancelledError())

    with pytest.raises(asyncio.CancelledError):
        await _chat(turn)

    turn.messages.mark_failed.assert_awaited_once_with(
        message_id=turn.assistant.id,
        status=MessageStatusEnum.CANCELLED,
        error_code="CLIENT_DISCONNECTED",
    )


@pytest.mark.asyncio
async def test_chat_that_cannot_open_the_turn_marks_nothing(
    turn: _Turn,
    mock_orchestrator: MagicMock,
) -> None:
    turn.messages.open_turn = AsyncMock(side_effect=RuntimeError("db down"))

    with pytest.raises(RuntimeError):
        await _chat(turn)

    turn.messages.mark_failed.assert_not_awaited()
    mock_orchestrator.handle.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_failed_turn_has_no_usage_warning(
    turn: _Turn,
    mock_orchestrator: MagicMock,
    mock_token_quota: MagicMock,
) -> None:
    """Its calls are recorded as they are made (llm_call_token_usage); no warning is built."""

    mock_orchestrator.handle = AsyncMock(side_effect=RuntimeError("boom"))

    with pytest.raises(RuntimeError):
        await _chat(turn)

    mock_token_quota.turn_warning.assert_not_called()


# ---------------------------------------------------------- stream_chat()


@pytest.mark.asyncio
async def test_stream_saves_the_answer_before_sending_any_of_its_text(
    turn: _Turn,
    mock_orchestrator: MagicMock,
) -> None:
    prepared = ChatStreamChunkDTO(kind="prepared", response=turn.response)
    final = ChatStreamChunkDTO(is_final=True, response=turn.response)
    mock_orchestrator.stream = _orchestrator_stream(
        [_progress(), prepared, _slice("Article 21 "), _slice("protects..."), final]
    )

    received = []
    saved_when_received = []
    async for chunk in _stream(turn):
        received.append(chunk)
        saved_when_received.append("finalize" in turn.calls)

    # prepared is consumed, never forwarded.
    assert [c.kind for c in received] == ["content"] * 4
    assert saved_when_received == [False, True, True, True]
    assert turn.calls.count("finalize") == 1
    assert turn.calls.count("commit") == 2
    assert received[-1].is_final is True
    assert received[-1].metadata["assistant_event_id"] == str(turn.assistant.id)
    turn.messages.mark_failed.assert_not_awaited()


@pytest.mark.asyncio
async def test_stream_without_prepared_saves_on_the_final_chunk(
    turn: _Turn,
    mock_orchestrator: MagicMock,
) -> None:
    """Early-return paths (a refusal) carry the answer on the final chunk."""

    mock_orchestrator.stream = _orchestrator_stream(
        [ChatStreamChunkDTO(content="Refused.", is_final=True, response=turn.response)]
    )

    received = [chunk async for chunk in _stream(turn)]

    assert len(received) == 1
    assert turn.calls.count("finalize") == 1
    assert turn.calls.index("finalize") > turn.calls.index("commit")


@pytest.mark.asyncio
async def test_stream_closed_before_prepared_is_a_cancelled_turn(
    turn: _Turn,
    mock_orchestrator: MagicMock,
) -> None:
    prepared = ChatStreamChunkDTO(kind="prepared", response=turn.response)
    mock_orchestrator.stream = _orchestrator_stream([_progress(), prepared])

    stream = _stream(turn)
    await stream.__anext__()
    await stream.aclose()

    turn.messages.mark_failed.assert_awaited_once_with(
        message_id=turn.assistant.id,
        status=MessageStatusEnum.CANCELLED,
        error_code="CLIENT_DISCONNECTED",
    )
    turn.messages.finalize.assert_not_awaited()


@pytest.mark.asyncio
async def test_stream_cancelled_while_awaiting_before_prepared_is_a_cancelled_turn(
    turn: _Turn,
    mock_orchestrator: MagicMock,
) -> None:
    mock_orchestrator.stream = _orchestrator_stream([], error=asyncio.CancelledError())

    with pytest.raises(asyncio.CancelledError):
        async for _chunk in _stream(turn):
            pass

    turn.messages.mark_failed.assert_awaited_once_with(
        message_id=turn.assistant.id,
        status=MessageStatusEnum.CANCELLED,
        error_code="CLIENT_DISCONNECTED",
    )


@pytest.mark.asyncio
async def test_stream_closed_after_prepared_keeps_the_saved_answer(
    turn: _Turn,
    mock_orchestrator: MagicMock,
) -> None:
    prepared = ChatStreamChunkDTO(kind="prepared", response=turn.response)
    final = ChatStreamChunkDTO(is_final=True, response=turn.response)
    mock_orchestrator.stream = _orchestrator_stream(
        [prepared, _slice("Article 21 "), _slice("protects..."), final]
    )

    stream = _stream(turn)
    await stream.__anext__()
    await stream.aclose()

    assert turn.calls.count("finalize") == 1
    turn.messages.mark_failed.assert_not_awaited()


@pytest.mark.asyncio
async def test_stream_failure_before_prepared_is_a_failed_turn(
    turn: _Turn,
    mock_orchestrator: MagicMock,
) -> None:
    mock_orchestrator.stream = _orchestrator_stream(
        [_progress()],
        error=RequestTokenQuotaExceededError(quota=10, used=5, requested=20),
    )

    with pytest.raises(RequestTokenQuotaExceededError):
        async for _chunk in _stream(turn):
            pass

    turn.messages.mark_failed.assert_awaited_once_with(
        message_id=turn.assistant.id,
        status=MessageStatusEnum.FAILED,
        error_code="REQUEST_TOKEN_QUOTA_EXCEEDED",
    )


@pytest.mark.asyncio
async def test_stream_with_a_provisional_draft_saves_on_prepared_before_the_correction(
    turn: _Turn,
    mock_orchestrator: MagicMock,
) -> None:
    """chat.provisional_stream on: the draft is sent before the save point."""

    draft = ChatStreamChunkDTO(
        content="draft", metadata={"status": "provisional", "mode": "snapshot"}
    )
    prepared = ChatStreamChunkDTO(kind="prepared", response=turn.response)
    correction = ChatStreamChunkDTO(
        content=ANSWER,
        event="correction",
        metadata={"status": "corrected", "reason": "answer_replaced"},
    )
    final = ChatStreamChunkDTO(is_final=True, response=turn.response)
    mock_orchestrator.stream = _orchestrator_stream([draft, prepared, correction, final])

    saved_when_received = []
    events = []
    async for chunk in _stream(turn):
        events.append(chunk.event)
        saved_when_received.append("finalize" in turn.calls)

    assert events == ["message", "correction", "message"]
    assert saved_when_received == [False, True, True]


@pytest.mark.asyncio
async def test_stream_draft_then_disconnect_before_prepared_is_cancelled(
    turn: _Turn,
    mock_orchestrator: MagicMock,
) -> None:
    draft = ChatStreamChunkDTO(
        content="draft", metadata={"status": "provisional", "mode": "snapshot"}
    )
    prepared = ChatStreamChunkDTO(kind="prepared", response=turn.response)
    mock_orchestrator.stream = _orchestrator_stream([draft, prepared])

    stream = _stream(turn)
    await stream.__anext__()
    await stream.aclose()

    turn.messages.mark_failed.assert_awaited_once_with(
        message_id=turn.assistant.id,
        status=MessageStatusEnum.CANCELLED,
        error_code="CLIENT_DISCONNECTED",
    )


# ---------------------------------------------------------------- flag off


@pytest.mark.asyncio
async def test_flag_off_never_forwards_a_prepared_chunk(
    turn: _Turn,
    mock_orchestrator: MagicMock,
    mock_message_service: MagicMock,
) -> None:
    """An orchestrator on a newer config snapshot may still emit one."""

    mock_message_service.create = AsyncMock(side_effect=[turn.user, turn.assistant])
    turn.service._conversation_summarization_service.ensure_summarized = AsyncMock(
        side_effect=lambda *, conversation: conversation
    )
    prepared = ChatStreamChunkDTO(kind="prepared", response=turn.response)
    final = ChatStreamChunkDTO(is_final=True, response=turn.response)
    mock_orchestrator.stream = _orchestrator_stream([prepared, _slice(ANSWER), final])

    with runtime_config_scope(RuntimeConfig(chat_turn_lifecycle=False)):
        received = [chunk async for chunk in _stream(turn)]

    assert [c.kind for c in received] == ["content", "content"]
    turn.messages.open_turn.assert_not_awaited()


# ----------------------------------------------------------------------
# A disconnect under Starlette's BaseHTTPMiddleware (what the app runs):
# the request is cancelled through an anyio cancel scope, which raises
# CancelledError again at every later await that suspends. The fakes
# below suspend (asyncio.sleep(0)), as the real session calls do.
# ----------------------------------------------------------------------


def _suspending(turn: _Turn) -> None:
    """Make the turn's status write and rollback suspend, as real I/O does."""

    def record(name: str):
        async def call(*_args, **_kwargs):
            await asyncio.sleep(0)
            turn.calls.append(name)

        return AsyncMock(side_effect=call)

    turn.messages.mark_failed = record("mark_failed")
    turn.service.rollback = record("rollback")


def _app_under_base_http_middleware(turn: _Turn):
    from starlette.applications import Starlette
    from starlette.middleware import Middleware
    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.responses import JSONResponse, StreamingResponse
    from starlette.routing import Route

    class PassThrough(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            return await call_next(request)

    async def chat(_request):
        await _chat(turn)
        return JSONResponse({})

    async def stream(_request):
        async def body():
            async for chunk in _stream(turn):
                yield chunk.content

        return StreamingResponse(body())

    return Starlette(
        routes=[Route("/chat", chat, methods=["POST"]), Route("/stream", stream, methods=["POST"])],
        middleware=[Middleware(PassThrough)],
    )


async def _disconnect_while_running(turn: _Turn, path: str, reached: asyncio.Event) -> None:
    from httpx import ASGITransport, AsyncClient

    app = _app_under_base_http_middleware(turn)

    async def client() -> None:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as http:
            async with http.stream("POST", path) as response:
                await response.aread()

    task = asyncio.create_task(client())
    await asyncio.wait_for(reached.wait(), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    for _ in range(100):  # the shielded write finishes on its own
        if "mark_failed" in turn.calls:
            break
        await asyncio.sleep(0.01)


def _blocking(reached: asyncio.Event):
    async def wait(**_kwargs):
        reached.set()
        await asyncio.Event().wait()

    return wait


@pytest.mark.asyncio
async def test_chat_disconnect_under_base_http_middleware_marks_the_turn_cancelled(
    turn: _Turn,
    mock_orchestrator: MagicMock,
) -> None:
    _suspending(turn)
    reached = asyncio.Event()
    mock_orchestrator.handle = AsyncMock(side_effect=_blocking(reached))

    await _disconnect_while_running(turn, "/chat", reached)

    turn.messages.mark_failed.assert_awaited_once_with(
        message_id=turn.assistant.id,
        status=MessageStatusEnum.CANCELLED,
        error_code="CLIENT_DISCONNECTED",
    )
    # The status write first, then the rollback; both ran to the end.
    assert turn.calls[-2:] == ["mark_failed", "rollback"]


@pytest.mark.asyncio
async def test_stream_disconnect_under_base_http_middleware_marks_the_turn_cancelled(
    turn: _Turn,
    mock_orchestrator: MagicMock,
) -> None:
    _suspending(turn)
    reached = asyncio.Event()

    async def stream(**kwargs):
        yield _progress()
        await _blocking(reached)(**kwargs)

    mock_orchestrator.stream = stream

    await _disconnect_while_running(turn, "/stream", reached)

    turn.messages.mark_failed.assert_awaited_once_with(
        message_id=turn.assistant.id,
        status=MessageStatusEnum.CANCELLED,
        error_code="CLIENT_DISCONNECTED",
    )
    assert turn.calls[-2:] == ["mark_failed", "rollback"]
