"""
User memory request and response schemas.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from core.constants import USER_MEMORY_MAX_CONTENT_CHARS
from core.enums import UserMemoryKindEnum, UserMemoryStatusEnum
from core.models.response import Page
from core.types import ConversationId, UserMemoryId


class UpdateMemorySettingsRequest(BaseModel):
    """
    Request payload for turning long-term memory on or off.
    """

    model_config = ConfigDict(
        extra="forbid",
    )

    enabled: bool = Field(
        description=(
            "True: allow the assistant to save short, durable facts you state "
            "(preferences, profile details) and use them in later conversations. "
            "False: stop, AND permanently delete every memory saved so far. "
            "Turning it off cannot be undone."
        ),
    )


_CONTENT_DESCRIPTION = (
    "One short, durable fact. Whitespace is collapsed before it is checked "
    f"and stored; at most {USER_MEMORY_MAX_CONTENT_CHARS} characters after that. "
    "Identifiers, contact details and person or organization names are "
    "rejected (422 MEMORY_CONTENT_REJECTED)."
)


class CreateMemoryRequest(BaseModel):
    """
    Request payload for saving a memory the user wrote.
    """

    model_config = ConfigDict(
        extra="forbid",
    )

    content: str = Field(
        description=_CONTENT_DESCRIPTION,
    )

    kind: UserMemoryKindEnum = Field(
        default=UserMemoryKindEnum.FACT,
        description="What sort of fact this is. Defaults to fact.",
    )


class UpdateMemoryRequest(BaseModel):
    """
    Request payload for editing a memory. At least one field is required;
    a field left out keeps its current value.
    """

    model_config = ConfigDict(
        extra="forbid",
    )

    content: str | None = Field(
        default=None,
        description=_CONTENT_DESCRIPTION,
    )

    kind: UserMemoryKindEnum | None = Field(
        default=None,
        description="What sort of fact this is.",
    )

    @model_validator(mode="after")
    def _require_a_change(self) -> UpdateMemoryRequest:
        if self.content is None and self.kind is None:
            raise ValueError("Give content, kind or both.")

        return self


class MemorySettingsResponse(BaseModel):
    """
    The user's account-level memory setting.
    """

    model_config = ConfigDict(
        extra="forbid",
    )

    enabled: bool = Field(
        description="Whether long-term memory is on. Off unless the user turned it on.",
    )

    consent_updated_at: datetime | None = Field(
        default=None,
        description="When this setting last changed. Null if it never has.",
    )


class MemoryItemResponse(BaseModel):
    """
    One saved memory, as shown to the user who owns it.
    """

    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
    )

    id: UserMemoryId

    kind: UserMemoryKindEnum

    content: str

    status: UserMemoryStatusEnum

    confidence: float

    source_conversation_id: ConversationId | None = None

    last_used_at: datetime

    expires_at: datetime | None = None

    created_at: datetime


class MemoryListResponse(
    Page[MemoryItemResponse],
):
    """
    Paginated list of the user's saved memories.
    """

    pass
