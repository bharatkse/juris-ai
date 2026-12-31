"""The MCP gateway's send switches (/admin/send-switches)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)

_Name = Annotated[str, StringConstraints(min_length=1, max_length=255)]


class ChangeSendSwitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    server: _Name | None = Field(default=None, description="Null: every server.")
    tool: _Name | None = Field(default=None, description="Null: every tool of the server.")
    blocked: StrictBool = Field(description="True stops these sends, false allows them again.")
    reason: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=10, max_length=500)
    ] = Field(description="Why. Recorded with who and when.")

    @model_validator(mode="after")
    def _a_tool_has_a_server(self) -> Self:
        if self.tool is not None and self.server is None:
            raise ValueError("A tool needs its server.")
        return self


class SendSwitchResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    server: str | None = Field(default=None, description="Null: every server.")
    tool: str | None = Field(default=None, description="Null: every tool of the server.")
    blocked: bool
    changed_at: datetime | None = Field(default=None, description="Null: never changed.")
    changed_by: str | None = Field(
        default=None, description="A user's id, or `command:<name>` for the operator's command."
    )


class SendSwitchesResponse(BaseModel):
    """A message is sent only if nothing here blocks it."""

    model_config = ConfigDict(from_attributes=True)

    blocked_by_setting: bool = Field(
        description="The gateway runs with MCP_GATEWAY_BLOCK_WRITES: nothing is sent, "
        "whatever the switches say."
    )
    switches: list[SendSwitchResponse] = Field(
        description="The one for all sends first, then each server and its sending tools."
    )
    running: int = Field(
        description="Sends that had started and may not have ended yet. They are not stopped."
    )
