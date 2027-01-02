"""
MessageService's chat.turn_lifecycle methods (open_turn, finalize,
mark_failed), the summarization read behind the flag, and the executor's
resume context (R24).
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from agentic.execution.config import ExecutionTimeoutPolicy
from agentic.execution.executor import Executor
from agentic.execution.schemas.result import ExecutionResultSchema
from application.services import message as message_module
from application.services.conversation_summarization import (
    SUMMARIZATION_FETCH_LIMIT,
    ConversationSummarizationService,
)
from application.services.message import MessageService
from core.dto.agent_action import ProposalAnswer
from core.enums import MessageRoleEnum, MessageStatusEnum
from tests.unit.factories.conversation import ConversationFactory
from tests.unit.factories.message import MessageFactory


@pytest.fixture
def repository() -> MagicMock:
    repository = MagicMock()
    repository.persist = AsyncMock(side_effect=lambda message: message)
    repository.finalize = AsyncMock(side_effect=lambda message: message)
    repository.mark_failed = AsyncMock(return_value=True)
    return repository


@pytest.mark.asyncio
async def test_open_turn_creates_a_complete_question_and_a_streaming_answer(
    repository: MagicMock,
) -> None:
    service = MessageService(session=AsyncMock(), repository=repository)
    conversation_id = "conv_" + "a" * 32
    request_id = uuid4()

    user, assistant = await service.open_turn(
        conversation_id=conversation_id,
        request_id=request_id,
        content="Is this enforceable?",
    )

    assert (user.role, user.status, user.content) == (
        MessageRoleEnum.USER,
        "complete",
        "Is this enforceable?",
    )
    assert (assistant.role, assistant.status, assistant.content) == (
        MessageRoleEnum.ASSISTANT,
        "streaming",
        "",
    )
    assert assistant.parent_message_id == user.id
    assert user.request_id == assistant.request_id == request_id
    assert repository.persist.await_count == 2


@pytest.mark.asyncio
async def test_finalize_fills_the_answer_and_completes_it(repository: MagicMock) -> None:
    service = MessageService(session=AsyncMock(), repository=repository)
    message = MessageFactory.build(role=MessageRoleEnum.ASSISTANT, content="", status="streaming")

    await service.finalize(
        message=message,
        content="Yes.",
        metadata={"answered": True},
        citations=None,
    )

    assert (message.content, message.status, message.error_code) == ("Yes.", "complete", None)
    assert message.message_metadata == {"answered": True}
    repository.finalize.assert_awaited_once_with(message)


@pytest.mark.asyncio
async def test_mark_failed_commits_on_its_own_session() -> None:
    request_session = AsyncMock()
    own_session = AsyncMock()

    @asynccontextmanager
    async def factory():
        yield own_session

    service = MessageService(
        session=request_session,
        repository=MagicMock(),
        status_session_factory=factory,
    )

    with patch.object(message_module, "MessageRepository") as repository_class:
        repository_class.return_value.mark_failed = AsyncMock(return_value=True)
        await service.mark_failed(
            message_id="msg_" + "b" * 32,
            status=MessageStatusEnum.FAILED,
            error_code="PLANNING_TIMEOUT",
        )

    repository_class.assert_called_once_with(session=own_session)
    repository_class.return_value.mark_failed.assert_awaited_once_with(
        message_id="msg_" + "b" * 32,
        status=MessageStatusEnum.FAILED,
        error_code="PLANNING_TIMEOUT",
    )
    own_session.commit.assert_awaited_once()
    request_session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_mark_failed_never_raises() -> None:
    @asynccontextmanager
    async def factory():
        raise ConnectionError("database unreachable")
        yield  # pragma: no cover

    service = MessageService(
        session=AsyncMock(),
        repository=MagicMock(),
        status_session_factory=factory,
    )

    await service.mark_failed(
        message_id="msg_" + "b" * 32,
        status=MessageStatusEnum.CANCELLED,
        error_code="CLIENT_DISCONNECTED",
    )


@pytest.mark.asyncio
async def test_summarization_reads_context_messages_after_the_anchor_in_sql() -> None:
    anchor = datetime(2026, 12, 1, tzinfo=UTC)
    conversation = ConversationFactory.build(rolling_summary_through_created_at=anchor)
    messages = MagicMock()
    messages.list_unsummarized = AsyncMock(return_value=[])
    messages.list = AsyncMock()
    service = ConversationSummarizationService(
        session=AsyncMock(),
        message_service=messages,
        llm_client=MagicMock(),
    )

    result = await service.ensure_summarized(conversation=conversation, turn_lifecycle=True)

    assert result is conversation
    messages.list_unsummarized.assert_awaited_once_with(
        conversation_id=conversation.id,
        after=anchor,
        limit=SUMMARIZATION_FETCH_LIMIT,
    )
    messages.list.assert_not_awaited()


@pytest.mark.asyncio
@patch("agentic.execution.executor.ExecutionSession")
async def test_executor_resume_uses_the_paused_runs_ids(
    mock_session_class: MagicMock,
) -> None:
    session = MagicMock()
    session.resume = AsyncMock(return_value=MagicMock(spec=ExecutionResultSchema))
    mock_session_class.return_value = session
    executor = Executor(
        graph_factory=MagicMock(),
        state_assembler=MagicMock(),
        timeout_policy=ExecutionTimeoutPolicy(),
        tool_execution_service=MagicMock(),
        attachment_parser=MagicMock(),
        run_tracker=MagicMock(),
    )

    await executor.resume(
        thread_id="thread-1",
        user_id="user-1",
        conversation_id="conv-1",
        plan=MagicMock(),
        action_workflow_service=MagicMock(),
        approved=False,
        tool_result=None,
        proposal=ProposalAnswer(number=1, call_hash="hash"),
        execution_id="e" * 32,
        message_id="msg_" + "f" * 32,
    )

    context = mock_session_class.call_args.kwargs["context"]
    assert context.execution_id == "e" * 32
    assert context.message_id == "msg_" + "f" * 32


@pytest.mark.asyncio
@patch("agentic.execution.executor.ExecutionSession")
async def test_executor_resume_without_ids_keeps_the_placeholders(
    mock_session_class: MagicMock,
) -> None:
    session = MagicMock()
    session.resume = AsyncMock(return_value=MagicMock(spec=ExecutionResultSchema))
    mock_session_class.return_value = session
    executor = Executor(
        graph_factory=MagicMock(),
        state_assembler=MagicMock(),
        timeout_policy=ExecutionTimeoutPolicy(),
        tool_execution_service=MagicMock(),
        attachment_parser=MagicMock(),
        run_tracker=MagicMock(),
    )

    await executor.resume(
        thread_id="thread-1",
        user_id="user-1",
        conversation_id="conv-1",
        plan=MagicMock(),
        action_workflow_service=MagicMock(),
        approved=False,
        tool_result=None,
        proposal=ProposalAnswer(number=1, call_hash="hash"),
    )

    context = mock_session_class.call_args.kwargs["context"]
    assert (context.execution_id, context.message_id) == ("resume", "resume")
