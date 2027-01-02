"""
The audit of MCP tool calls, for administrators (/admin/mcp-calls). The MCP
gateway keeps it, records every opening and search with its reason, and
checks the administrator's role again. Without the gateway there is no audit:
calls made directly aren't recorded in it.
"""

from __future__ import annotations

from typing import Protocol

from core.dto.clients.mcp_audit import AuditedCallFilter, AuditedCallPage, OpenedCall
from core.exceptions.mcp import MCPAuditUnavailableError


class McpAuditPort(Protocol):
    async def list_calls(
        self, wanted: AuditedCallFilter, *, admin_id: str, offset: int, limit: int
    ) -> AuditedCallPage: ...

    async def search_calls(
        self, *, recipient: str, reason: str, admin_id: str, offset: int, limit: int
    ) -> AuditedCallPage: ...

    async def open_call(self, call_id: str, *, reason: str, admin_id: str) -> OpenedCall: ...


class McpAuditService:
    def __init__(self, *, audit: McpAuditPort | None) -> None:
        self._audit = audit

    async def list_calls(
        self, wanted: AuditedCallFilter, *, admin_id: str, offset: int, limit: int
    ) -> AuditedCallPage:
        return await self._on().list_calls(wanted, admin_id=admin_id, offset=offset, limit=limit)

    async def search_calls(
        self, *, recipient: str, reason: str, admin_id: str, offset: int, limit: int
    ) -> AuditedCallPage:
        return await self._on().search_calls(
            recipient=recipient, reason=reason, admin_id=admin_id, offset=offset, limit=limit
        )

    async def open_call(self, call_id: str, *, reason: str, admin_id: str) -> OpenedCall:
        return await self._on().open_call(call_id, reason=reason, admin_id=admin_id)

    def _on(self) -> McpAuditPort:
        if self._audit is None:
            raise MCPAuditUnavailableError("The MCP gateway is off, so there is no audit of calls.")
        return self._audit
