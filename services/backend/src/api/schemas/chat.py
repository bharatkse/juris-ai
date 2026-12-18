"""
Chat request and response schemas.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, get_args

from fastapi import File, Form, UploadFile
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from agentic.orchestration.schemas.response import (
    Citation,
    ResponseMetadata,
    ResponseTokenUsage,
    Source,
)
from api.schemas.message import MessageResponse
from core.enums import ApprovalStatusEnum, MessageRoleEnum
from core.types import ConversationId, MessageId


class ChatRequest(BaseModel):
    """
    Request payload for chatting with the assistant.
    """

    model_config = ConfigDict(
        extra="forbid",
    )

    conversation_id: ConversationId

    message: str = Field(
        min_length=1,
        max_length=10_000,
        description="User message.",
    )

    files: list[UploadFile] = Field(
        default_factory=list,
        description="Documents attached to the chat message.",
    )

    @classmethod
    def as_form(
        cls,
        conversation_id: ConversationId = Form(...),
        message: str = Form(...),
        files: list[UploadFile] = File(default=[]),
    ) -> ChatRequest:
        return cls(
            conversation_id=conversation_id,
            message=message,
            files=files,
        )


class ConversationEventResponse(BaseModel):
    """
    Deprecated: the message shape POST /chat returned as ``user_event`` and
    ``assistant_event`` before they became ``user_message`` and
    ``assistant_message`` (MessageResponse). Kept unchanged, including the
    ``event_metadata`` key, for clients that still read it.
    """

    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
    )

    id: MessageId

    conversation_id: ConversationId

    # Read from the ORM's renamed attributes; the wire names stay
    # until the API stage of the rename.
    parent_event_id: MessageId | None = Field(
        validation_alias=AliasChoices("parent_message_id", "parent_event_id"),
    )

    role: MessageRoleEnum

    content: str

    metadata: dict[str, Any] = Field(
        default_factory=dict,
        alias="event_metadata",
        validation_alias=AliasChoices("message_metadata", "event_metadata"),
    )

    created_at: datetime


class AIResponse(BaseModel):
    """
    Assistant response returned by the chat API.
    """

    model_config = ConfigDict(
        extra="forbid",
    )

    content: str

    citations: list[Citation] = Field(
        default_factory=list,
    )

    sources: list[Source] = Field(
        default_factory=list,
    )

    usage: ResponseTokenUsage = Field(
        default_factory=ResponseTokenUsage,
    )

    metadata: ResponseMetadata = Field(
        default_factory=ResponseMetadata,
    )


class UsageWarning(BaseModel):
    """
    The turn left the user at 80% or more of a token quota window: the
    window most used relative to its limit, counting this turn's tokens.
    """

    quota_window: Literal["daily", "weekly"]
    used: int
    limit: int
    resets_at: datetime


class ChatResponse(BaseModel):
    """
    Chat response.
    """

    model_config = ConfigDict(
        extra="forbid",
    )

    conversation_id: ConversationId

    response: AIResponse

    user_message: MessageResponse

    assistant_message: MessageResponse

    user_event: ConversationEventResponse = Field(
        description="Deprecated: use `user_message`.",
        json_schema_extra={"deprecated": True},
    )

    assistant_event: ConversationEventResponse = Field(
        description="Deprecated: use `assistant_message`.",
        json_schema_extra={"deprecated": True},
    )

    usage_warning: UsageWarning | None = None


class ChatStreamResponse(BaseModel):
    """
    Streamed chat response.
    """

    model_config = ConfigDict(
        extra="forbid",
    )

    content: str

    is_final: bool = False

    metadata: dict[str, Any] = Field(
        default_factory=dict,
    )


# ---------------------------------------------------------------------------
# /chat/stream events (text/event-stream). Each SSE `data:` line is one of
# these, by event name: `progress`, `message`, `correction`, `complete`,
# `error` (the error envelope's `error` object); between events, an SSE
# comment line `: keep-alive`. Documented in OpenAPI through
# ChatStreamEvent; the endpoint serializes through ChatStreamResponse.
#
# ChatStreamResponse dumps every field, defaults included, so in the
# published (serialization) schema a defaulted field is required: it is
# always on the wire. Not for ChatStreamMessageMetadata, whose producers
# send phase/mode only when they apply.
# ---------------------------------------------------------------------------

_ALWAYS_SENT = ConfigDict(json_schema_serialization_defaults_required=True)


class ChatStreamMessageMetadata(BaseModel):
    """
    status: "working" (progress, empty content, with phase), "streaming"
    (a slice of the reviewed answer, mode "delta": append), "provisional"
    (the PII-redacted draft before the final checks, mode "snapshot":
    replaces any earlier draft; chat.provisional_stream only).
    """

    model_config = ConfigDict(extra="allow")

    status: Literal["working", "streaming", "provisional"]
    phase: str | None = None
    mode: Literal["delta", "snapshot"] | None = None


class ChatStreamMessageEvent(BaseModel):
    """`message` event."""

    model_config = _ALWAYS_SENT

    content: str
    is_final: Literal[False] = False
    metadata: ChatStreamMessageMetadata


class ChatStreamCorrectionMetadata(BaseModel):
    model_config = ConfigDict(extra="allow", json_schema_serialization_defaults_required=True)

    status: Literal["corrected"] = "corrected"
    mode: Literal["snapshot"] = "snapshot"
    reason: Literal["answer_replaced", "redacted", "blocked", "no_answer", "revising"]


class ChatStreamCorrectionEvent(BaseModel):
    """
    `correction` event (chat.provisional_stream only): the final checks
    changed the draft already sent. ``content`` replaces everything shown
    so far (empty for reason "revising": the draft is withdrawn while a
    new answer is generated).
    """

    model_config = _ALWAYS_SENT

    content: str
    is_final: Literal[False] = False
    metadata: ChatStreamCorrectionMetadata


class ChatStreamApproval(BaseModel):
    """
    The orchestrator's approval (agentic ApprovalResponse) as the
    `complete` event sends it, when the turn paused for one.
    """

    approval_id: str
    status: ApprovalStatusEnum
    expires_at: datetime


class ChatStreamCompleteMetadata(BaseModel):
    model_config = ConfigDict(extra="allow", json_schema_serialization_defaults_required=True)

    status: Literal["complete"] = "complete"
    citations: list[Citation] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)
    usage: ResponseTokenUsage
    response_metadata: ResponseMetadata
    approval: ChatStreamApproval | None = None
    conversation_id: ConversationId
    user_message_id: MessageId
    assistant_message_id: MessageId
    user_event_id: MessageId = Field(
        description="Deprecated: use `user_message_id`.",
        json_schema_extra={"deprecated": True},
    )
    assistant_event_id: MessageId = Field(
        description="Deprecated: use `assistant_message_id`.",
        json_schema_extra={"deprecated": True},
    )
    usage_warning: UsageWarning | None = None


class ChatStreamCompleteEvent(BaseModel):
    """
    `complete` event, sent once the assistant message is saved. Its
    ``content`` is empty when the answer was streamed (slices, or a draft
    plus any correction), else the whole text (a refusal or fallback).
    """

    model_config = _ALWAYS_SENT

    content: str
    is_final: Literal[True] = True
    metadata: ChatStreamCompleteMetadata


ProgressPhase = Literal["planning", "searching", "drafting", "reviewing"]
PROGRESS_PHASES: frozenset[str] = frozenset(get_args(ProgressPhase))


class ChatStreamProgressEvent(BaseModel):
    """
    `progress` event: the turn moved to a new phase. Sent whatever
    chat.provisional_stream is, the first within 2 s of the turn starting.
    ``elapsed_ms`` counts from the start of the stream. Between events the
    stream carries an SSE comment (`: keep-alive`) every
    CHAT_STREAM_KEEPALIVE_S seconds (default 10, at most 15).
    """

    model_config = ConfigDict(extra="forbid")

    phase: ProgressPhase
    elapsed_ms: int = Field(ge=0)


ChatStreamEvent = (
    ChatStreamMessageEvent
    | ChatStreamCorrectionEvent
    | ChatStreamProgressEvent
    | ChatStreamCompleteEvent
)
