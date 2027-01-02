"""
The MCP gateway's send switches (services/mcp-gateway/README.md, "Stopping sends").
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class SendSwitchDTO:
    # None: every server, or every tool of the server.
    server: str | None = None
    tool: str | None = None
    blocked: bool
    # None: never changed.
    changed_at: datetime | None = None
    changed_by: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class SendSwitchesDTO:
    # The gateway's own setting: nothing is sent, whatever the switches say.
    blocked_by_setting: bool
    switches: list[SendSwitchDTO]
    # Sends that started before a change and may still run.
    running: int
