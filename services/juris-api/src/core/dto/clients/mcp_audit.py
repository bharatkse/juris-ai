"""
What the MCP gateway's audit says about a tool call
(services/mcp-gateway/README.md, "Audit").
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal


@dataclass(frozen=True, slots=True, kw_only=True)
class AuditedCall:
    call_id: str
    received_at: datetime
    # None: no outcome is recorded.
    finished_at: datetime | None = None
    user_id: str
    role: str | None = None
    agent: str | None = None
    # None: not a registered name; what was typed is in the content.
    server: str | None = None
    tool: str | None = None
    # completed | not_sent | failed | unknown | unfinished
    outcome: str
    reason: str | None = None
    rule: str | None = None
    latency_ms: int | None = None
    # Whether arguments and results can still be opened.
    content: Literal["kept", "erased", "none"]


@dataclass(frozen=True, slots=True, kw_only=True)
class AuditOpening:
    user_id: str
    at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class OpenedCall(AuditedCall):
    # The arguments as sent, and a write's result. None once erased.
    request: dict[str, Any] | None = None
    result: dict[str, Any] | None = None
    # Everyone who opened it, this time included.
    opened: list[AuditOpening] = field(default_factory=list)


@dataclass(frozen=True, slots=True, kw_only=True)
class AuditedCallPage:
    items: list[AuditedCall]
    total: int


@dataclass(frozen=True, slots=True, kw_only=True)
class AuditedCallFilter:
    user_id: str | None = None
    server: str | None = None
    tool: str | None = None
    outcome: str | None = None
    since: datetime | None = None
    until: datetime | None = None
