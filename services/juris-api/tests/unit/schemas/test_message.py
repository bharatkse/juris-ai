"""
RN-B1: the message contract. New ids are msg_, old evnt_ ids still
validate, and the old names stay as deprecated aliases.
"""

from datetime import UTC, datetime

import pytest
from pydantic import BaseModel, ValidationError

from adapters.persistence.sqlalchemy.models.message import Message
from api.schemas.chat import ChatResponse, ChatStreamCompleteMetadata
from api.schemas.message import MessageResponse, approval_id_of
from core.dto.approval import ApprovalStateDTO
from core.enums import (
    AnswerBasisEnum,
    ApprovalStatusEnum,
    HitlResumeStatusEnum,
    MessageRoleEnum,
    MessageStatusEnum,
    NotSentReasonEnum,
    SendOutcomeEnum,
)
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


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ({"answer_basis": "general_knowledge"}, AnswerBasisEnum.GENERAL_KNOWLEDGE),
        ({"answer_basis": "library"}, AnswerBasisEnum.LIBRARY),
        ({"answer_basis": "tool_evidence"}, AnswerBasisEnum.TOOL_EVIDENCE),
        ({"answer_basis": "something_new"}, None),
        ({"answer_basis": None}, None),
        ({}, None),
    ],
)
def test_message_response_types_answer_basis_from_metadata(
    stored: dict, expected: AnswerBasisEnum | None
) -> None:
    message = MessageFactory.build(
        role=MessageRoleEnum.ASSISTANT,
        content="Article 21 protects life and personal liberty.",
        message_metadata={"agents": ["legal"], **stored},
    )

    response = MessageResponse.from_message(message)

    assert response.answer_basis == expected
    assert response.model_dump(mode="json")["answer_basis"] == (
        expected.value if expected else None
    )


def test_answer_basis_is_an_enum_in_the_message_and_stream_schemas() -> None:
    values = ["library", "general_knowledge", "tool_evidence"]
    message = MessageResponse.model_json_schema(mode="serialization")
    complete = ChatStreamCompleteMetadata.model_json_schema(mode="serialization")

    assert message["$defs"]["AnswerBasisEnum"]["enum"] == values
    assert complete["$defs"]["AnswerBasisEnum"]["enum"] == values
    assert {"$ref": "#/$defs/AnswerBasisEnum"} in message["properties"]["answer_basis"]["anyOf"]
    assert {"$ref": "#/$defs/AnswerBasisEnum"} in complete["$defs"]["ResponseMetadata"][
        "properties"
    ]["answer_basis"]["anyOf"]


@pytest.mark.parametrize(
    "stored",
    [
        # Every message saved so far, whatever happened to its approval.
        {"approval_id": "appr_1", "status": "waiting", "expires_at": "2026-12-01T00:00:00Z"},
        {"approval_id": "appr_1"},
    ],
)
def test_an_approval_is_shown_with_its_current_state(stored: dict) -> None:
    message = MessageFactory.build(assistant_message=True, message_metadata={"approval": stored})
    state = ApprovalStateDTO(
        status=ApprovalStatusEnum.APPROVED,
        resume_status=HitlResumeStatusEnum.FAILED,
        send_outcome=SendOutcomeEnum.SENT,
        can_retry=True,
    )

    response = MessageResponse.from_message(message, approvals={"appr_1": state})

    assert response.model_dump(mode="json")["metadata"]["approval"] == {
        **stored,
        "status": "approved",
        "resume_status": "failed",
        "send_outcome": "sent",
        "can_retry": True,
        "not_sent_reason": None,
        "retry_at": None,
        "can_renew": False,
        "from_own_account": False,
    }
    assert message.message_metadata == {"approval": stored}


def test_an_approval_held_back_by_a_limit_says_why_and_until_when() -> None:
    message = MessageFactory.build(
        assistant_message=True, message_metadata={"approval": {"approval_id": "appr_1"}}
    )
    state = ApprovalStateDTO(
        status=ApprovalStatusEnum.APPROVED,
        resume_status=HitlResumeStatusEnum.FAILED,
        send_outcome=SendOutcomeEnum.NOT_SENT,
        can_retry=True,
        not_sent_reason=NotSentReasonEnum.USER_HOUR_LIMIT,
        retry_at=datetime(2026, 12, 31, 10, 30, tzinfo=UTC),
    )

    response = MessageResponse.from_message(message, approvals={"appr_1": state})

    approval = response.model_dump(mode="json")["metadata"]["approval"]
    assert approval["not_sent_reason"] == "user_hour_limit"
    assert datetime.fromisoformat(approval["retry_at"]) == state.retry_at


@pytest.mark.parametrize("metadata", [None, {}, {"approval": None}, {"approval": "appr_1"}])
def test_a_message_without_an_approval_is_left_alone(metadata: dict | None) -> None:
    message = MessageFactory.build(assistant_message=True, message_metadata=metadata)

    assert approval_id_of(message) is None
    assert MessageResponse.from_message(message, approvals={}).metadata == (metadata or {})
