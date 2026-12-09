"""
Unit tests for the Message ORM model.
"""

from __future__ import annotations

from core.enums import MessageRoleEnum
from tests.unit.factories.conversation import ConversationFactory
from tests.unit.factories.message import MessageFactory


def test_role_defaults_to_user() -> None:
    """
    It should default to a user event.
    """

    event = MessageFactory()

    assert event.role == MessageRoleEnum.USER


def test_event_metadata_defaults_to_empty_dict() -> None:
    """
    It should initialize metadata.
    """

    event = MessageFactory()

    assert event.message_metadata == {}


def test_event_has_conversation() -> None:
    """
    It should belong to a conversation.
    """

    event = MessageFactory()

    assert event.conversation is not None


def test_user_message_trait() -> None:
    """
    It should create a user message.
    """

    event = MessageFactory(
        user_message=True,
    )

    assert event.role == MessageRoleEnum.USER


def test_assistant_message_trait() -> None:
    """
    It should create an assistant message.
    """

    event = MessageFactory(
        assistant_message=True,
    )

    assert event.role == MessageRoleEnum.ASSISTANT


def test_system_message_trait() -> None:
    """
    It should create a system message.
    """

    event = MessageFactory(
        system_message=True,
    )

    assert event.role == MessageRoleEnum.SYSTEM


def test_child_event_references_parent() -> None:
    """
    Child events should reference their parent.
    """

    conversation = ConversationFactory()

    parent = MessageFactory(
        conversation=conversation,
        user_message=True,
    )

    child = MessageFactory(
        conversation=conversation,
        assistant_message=True,
        parent_message=parent,
    )

    assert child.parent_message is parent


def test_parent_contains_child_event() -> None:
    """
    Parent events should contain child events.
    """

    conversation = ConversationFactory()

    parent = MessageFactory(
        conversation=conversation,
    )

    child = MessageFactory(
        conversation=conversation,
        parent_message=parent,
    )

    assert child in parent.child_messages


def test_parent_and_child_share_conversation() -> None:
    """
    Parent and child should belong to the same conversation.
    """

    conversation = ConversationFactory()

    parent = MessageFactory(
        conversation=conversation,
    )

    child = MessageFactory(
        conversation=conversation,
        parent_message=parent,
    )

    assert parent.conversation == child.conversation


def test_repr_contains_identifier() -> None:
    """
    It should include the identifier.
    """

    event = MessageFactory()

    assert event.id in repr(event)


def test_repr_contains_role() -> None:
    """
    It should include the role.
    """

    event = MessageFactory()

    assert event.role.value in repr(event)
