"""The audit of MCP tool calls (/admin/mcp-calls)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from core.constants import MAX_PAGE_SIZE
from core.models.response import Page

CallOutcome = Literal["completed", "not_sent", "failed", "unknown", "unfinished"]

_Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=500)]


class OpenMcpCallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: _Reason = Field(description="Why. Recorded with who and when, before anything opens.")


class SearchMcpCallsRequest(OpenMcpCallRequest):
    recipient: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)
    ] = Field(description="An email address or a channel, whole: parts of one find nothing.")
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=20, ge=1, le=MAX_PAGE_SIZE)


class McpCallResponse(BaseModel):
    """One call through the MCP gateway, without what it carried."""

    model_config = ConfigDict(from_attributes=True)

    call_id: str
    received_at: datetime
    finished_at: datetime | None = Field(default=None, description="Null: no outcome recorded.")
    user_id: str
    role: str | None = None
    agent: str | None = None
    server: str | None = Field(default=None, description="Null: not a registered server.")
    tool: str | None = Field(default=None, description="Null: not a registered tool.")
    outcome: str = Field(
        description="completed, not_sent, failed, unknown (a write that may have been made), or"
        " unfinished (no outcome was recorded; it may have been made, or still runs)."
    )
    reason: str | None = None
    rule: str | None = Field(default=None, description="The access policy rule that decided.")
    latency_ms: int | None = None
    content: Literal["kept", "erased", "none"] = Field(
        description="Whether arguments and result can still be opened."
    )


class McpCallListResponse(Page[McpCallResponse]):
    """Calls, newest first."""


class McpCallOpeningResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: str
    at: datetime


class OpenedMcpCallResponse(McpCallResponse):
    request: dict[str, Any] | None = Field(
        default=None,
        description="What was asked for: server, tool and arguments as sent,"
        " without those that were null.",
    )
    result: dict[str, Any] | None = Field(
        default=None, description="A write's result. What a read returned is not kept."
    )
    opened: list[McpCallOpeningResponse] = Field(
        description="Who opened this call and when, this time included."
    )
