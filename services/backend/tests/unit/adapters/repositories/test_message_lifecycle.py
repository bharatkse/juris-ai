"""
MessageRepository: the chat.turn_lifecycle reads and writes
(messages-design §4.2-4.3): open_turn, mark_failed, list_for_context,
list_unsummarized.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from core.enums import MessageRoleEnum, MessageStatusEnum
from tests.unit.factories.message import MessageFactory

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


async def _turn(
    repository,
    conversation,
    *,
    minute: int,
    answer_status: MessageStatusEnum = MessageStatusEnum.COMPLETE,
    question: str = "question",
    answer: str = "answer",
):
    """A USER message and its ASSISTANT answer, ``minute`` minutes after T0."""

    request_id = uuid4()
    user = await repository.create(
        MessageFactory.build(
            conversation=conversation,
            request_id=request_id,
            user_message=True,
            content=question,
            created_at=T0 + timedelta(minutes=minute),
        )
    )
    assistant = await repository.create(
        MessageFactory.build(
            conversation=conversation,
            request_id=request_id,
            assistant_message=True,
            parent_message=user,
            content=answer,
            status=answer_status.value,
            created_at=T0 + timedelta(minutes=minute, seconds=30),
        )
    )
    return user, assistant


@pytest.mark.asyncio
async def test_open_turn_persists_a_complete_question_and_a_streaming_answer(
    message_repository,
    conversation,
) -> None:
    request_id = uuid4()
    user = MessageFactory.build(conversation=conversation, request_id=request_id, user_message=True)
    assistant = MessageFactory.build(
        conversation=conversation,
        request_id=request_id,
        assistant_message=True,
        parent_message=user,
        content="",
        status=MessageStatusEnum.STREAMING.value,
    )

    await message_repository.open_turn(user_message=user, assistant_message=assistant)

    stored = await message_repository.list(conversation_id=conversation.id)
    assert [(m.role, m.status) for m in stored] == [
        (MessageRoleEnum.USER, "complete"),
        (MessageRoleEnum.ASSISTANT, "streaming"),
    ]
    assert stored[1].parent_message_id == stored[0].id


@pytest.mark.asyncio
async def test_status_defaults_to_complete_and_content_is_uncapped(
    message_repository,
    conversation,
) -> None:
    long_answer = "x" * 12_000

    created = await message_repository.create(
        MessageFactory.build(conversation=conversation, assistant_message=True, content=long_answer)
    )

    assert created.status == "complete"
    assert created.error_code is None
    assert created.content == long_answer


@pytest.mark.asyncio
async def test_mark_failed_changes_only_a_streaming_message(
    message_repository,
    conversation,
) -> None:
    _, streaming = await _turn(
        message_repository, conversation, minute=0, answer_status=MessageStatusEnum.STREAMING
    )
    _, complete = await _turn(message_repository, conversation, minute=1)

    changed = await message_repository.mark_failed(
        message_id=streaming.id,
        status=MessageStatusEnum.FAILED,
        error_code="PLANNING_TIMEOUT",
    )
    unchanged = await message_repository.mark_failed(
        message_id=complete.id,
        status=MessageStatusEnum.CANCELLED,
        error_code="CLIENT_DISCONNECTED",
    )

    assert changed is True
    assert unchanged is False
    await message_repository.refresh(streaming)
    await message_repository.refresh(complete)
    assert (streaming.status, streaming.error_code) == ("failed", "PLANNING_TIMEOUT")
    assert (complete.status, complete.error_code) == ("complete", None)


@pytest.mark.asyncio
async def test_context_leaves_out_failed_cancelled_and_in_progress_turns(
    message_repository,
    conversation,
) -> None:
    await _turn(message_repository, conversation, minute=0, question="q1", answer="a1")
    await _turn(
        message_repository,
        conversation,
        minute=1,
        question="q-failed",
        answer="",
        answer_status=MessageStatusEnum.FAILED,
    )
    await _turn(
        message_repository,
        conversation,
        minute=2,
        question="q-cancelled",
        answer="",
        answer_status=MessageStatusEnum.CANCELLED,
    )
    await _turn(message_repository, conversation, minute=3, question="q4", answer="a4")
    await _turn(
        message_repository,
        conversation,
        minute=4,
        question="q-now",
        answer="",
        answer_status=MessageStatusEnum.STREAMING,
    )

    context = await message_repository.list_for_context(conversation_id=conversation.id, limit=20)

    # The in-progress turn's question stays (ChatService drops the
    # current message by id); its streaming answer does not.
    assert [m.content for m in context] == ["q1", "a1", "q4", "a4", "q-now"]


@pytest.mark.asyncio
async def test_context_keeps_only_the_resumed_answer_of_a_hitl_turn(
    message_repository,
    conversation,
) -> None:
    user, _placeholder = await _turn(
        message_repository,
        conversation,
        minute=0,
        question="send it",
        answer="Waiting for your approval.",
    )
    await message_repository.create(
        MessageFactory.build(
            conversation=conversation,
            request_id=uuid4(),
            assistant_message=True,
            parent_message=user,
            content="Sent.",
            created_at=T0 + timedelta(minutes=5),
        )
    )

    context = await message_repository.list_for_context(conversation_id=conversation.id, limit=20)

    assert [m.content for m in context] == ["send it", "Sent."]


@pytest.mark.asyncio
async def test_context_is_the_most_recent_messages_oldest_first(
    message_repository,
    conversation,
) -> None:
    for minute in range(3):
        await _turn(
            message_repository,
            conversation,
            minute=minute,
            question=f"q{minute}",
            answer=f"a{minute}",
        )

    context = await message_repository.list_for_context(conversation_id=conversation.id, limit=3)

    assert [m.content for m in context] == ["a1", "q2", "a2"]


@pytest.mark.asyncio
async def test_unsummarized_applies_the_anchor_and_the_context_filter(
    message_repository,
    conversation,
) -> None:
    await _turn(message_repository, conversation, minute=0, question="old", answer="old-a")
    await _turn(
        message_repository,
        conversation,
        minute=1,
        question="q-failed",
        answer="",
        answer_status=MessageStatusEnum.FAILED,
    )
    await _turn(message_repository, conversation, minute=2, question="new", answer="new-a")

    after_anchor = await message_repository.list_unsummarized(
        conversation_id=conversation.id,
        after=T0 + timedelta(minutes=0, seconds=30),
        limit=500,
    )
    everything = await message_repository.list_unsummarized(
        conversation_id=conversation.id, after=None, limit=500
    )

    assert [m.content for m in after_anchor] == ["new", "new-a"]
    assert [m.content for m in everything] == ["old", "old-a", "new", "new-a"]


@pytest.mark.asyncio
async def test_an_incomplete_answer_stays_in_the_history_and_the_summary(
    message_repository,
    conversation,
) -> None:
    """Dropped, its question would be left in the context with no answer."""

    turn = await _turn(
        message_repository, conversation, minute=0, answer_status=MessageStatusEnum.INCOMPLETE
    )
    expected = [message.id for message in turn]

    context = await message_repository.list_for_context(conversation_id=conversation.id, limit=10)
    unsummarized = await message_repository.list_unsummarized(
        conversation_id=conversation.id, after=None, limit=10
    )

    assert [message.id for message in context] == expected
    assert [message.id for message in unsummarized] == expected


@pytest.mark.asyncio
async def test_an_incomplete_resumed_answer_hides_the_approval_placeholder(
    message_repository,
    conversation,
) -> None:
    user, placeholder = await _turn(message_repository, conversation, minute=0)
    resumed = await message_repository.create(
        MessageFactory.build(
            conversation=conversation,
            request_id=uuid4(),
            assistant_message=True,
            parent_message=user,
            status=MessageStatusEnum.INCOMPLETE.value,
            created_at=T0 + timedelta(minutes=5),
        )
    )

    context = await message_repository.list_for_context(conversation_id=conversation.id, limit=10)

    assert [message.id for message in context] == [user.id, resumed.id]
    assert placeholder.id not in {message.id for message in context}
