"""
RN-B1: the message contract. New ids are msg_, old evnt_ ids still
validate, and the old names stay as deprecated aliases.
"""

import pytest
from pydantic import BaseModel, ValidationError

from adapters.persistence.sqlalchemy.models.message import Message
from api.schemas.chat import ChatResponse, ChatStreamCompleteMetadata
from api.schemas.message import MessageResponse
from core.enums import MessageRoleEnum, MessageStatusEnum
from core.types import MessageId
from tests.unit.factories.message import MessageFactory


class _Model(BaseModel):
    id: MessageId


@pytest.mark.parametrize("prefix", ["msg", "evnt"])
def test_message_id_accepts_new_and_old_prefixes(prefix: str) -> None:
    identifier = f"{prefix}_" + "a" * 32

    assert _Model(id=identifier).id == identifier


@pytest.mark.parametrize("prefix", ["conv", "event", "msgs"])
def test_message_id_rejects_other_prefixes(prefix: str) -> None:
    with pytest.raises(ValidationError):
        _Model(id=f"{prefix}_" + "a" * 32)


def test_new_messages_get_the_msg_prefix() -> None:
    assert Message._id_prefix == "msg"
    assert MessageFactory.build().id.startswith("msg_")


def test_message_response_carries_status_error_code_and_parent() -> None:
    user = MessageFactory.build(role=MessageRoleEnum.USER)
    failed = MessageFactory.build(
        role=MessageRoleEnum.ASSISTANT,
        conversation=user.conversation,
        parent_message_id=user.id,
        status=MessageStatusEnum.FAILED.value,
        error_code="EXECUTION_TIMEOUT",
        content="",
    )

    response = MessageResponse.from_message(failed)
    payload = response.model_dump(mode="json")

    assert response.status is MessageStatusEnum.FAILED
    assert response.error_code == "EXECUTION_TIMEOUT"
    assert payload["parent_message_id"] == user.id
    assert payload["parent_event_id"] == user.id


def test_an_unflushed_message_reads_as_complete() -> None:
    message = MessageFactory.build(role=MessageRoleEnum.USER, status=None)

    assert MessageResponse.from_message(message).status is MessageStatusEnum.COMPLETE


def _properties(model: type[BaseModel]) -> dict:
    return model.model_json_schema(mode="serialization")["properties"]


@pytest.mark.parametrize(
    ("model", "deprecated", "current"),
    [
        (MessageResponse, ["parent_event_id"], ["parent_message_id"]),
        (
            ChatResponse,
            ["user_event", "assistant_event"],
            ["user_message", "assistant_message"],
        ),
        (
            ChatStreamCompleteMetadata,
            ["user_event_id", "assistant_event_id"],
            ["user_message_id", "assistant_message_id"],
        ),
    ],
)
def test_old_names_are_marked_deprecated_in_the_schema(
    model: type[BaseModel],
    deprecated: list[str],
    current: list[str],
) -> None:
    properties = _properties(model)

    for name in deprecated:
        assert properties[name].get("deprecated") is True, name
    for name in current:
        assert "deprecated" not in properties[name], name
