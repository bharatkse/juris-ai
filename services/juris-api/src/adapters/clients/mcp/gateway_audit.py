"""
Reads the MCP gateway's audit for an administrator. Every request carries its
own token, for the audit only: it can't call a tool.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from typing import Any, Protocol, TypeVar
from urllib.parse import quote

import httpx2
from pydantic import TypeAdapter

from adapters.clients.mcp.gateway_admin import GatewayAdminRequests
from core.dto.clients.mcp_audit import AuditedCallFilter, AuditedCallPage, OpenedCall
from core.exceptions.mcp import MCPAuditUnavailableError, MCPCallNotFoundError

T = TypeVar("T")

_PAGE = TypeAdapter(AuditedCallPage)
_CALL = TypeAdapter(OpenedCall)


class AuditTokens(Protocol):
    async def issue_for_audit(self, *, user_id: str) -> str:
        """Raises if the user has no role."""
        ...


class GatewayAuditClient:
    def __init__(
        self,
        *,
        base_url: str,
        tokens: AuditTokens,
        timeout_s: float,
        transport_factory: Callable[[], httpx2.AsyncBaseTransport] = httpx2.AsyncHTTPTransport,
    ) -> None:
        self._tokens = tokens
        self._requests = GatewayAdminRequests(
            url=f"{base_url}/audit/calls",
            timeout_s=timeout_s,
            transport_factory=transport_factory,
            operation="mcp_audit_read",
            unavailable=MCPAuditUnavailableError,
            not_found=MCPCallNotFoundError,
        )

    async def list_calls(
        self, wanted: AuditedCallFilter, *, admin_id: str, offset: int, limit: int
    ) -> AuditedCallPage:
        params: dict[str, Any] = {"offset": offset, "limit": limit}
        for name, value in asdict(wanted).items():
            if value is not None:
                params[name] = value.isoformat() if hasattr(value, "isoformat") else value
        return await self._send("GET", "", _PAGE, admin_id=admin_id, params=params)

    async def search_calls(
        self, *, recipient: str, reason: str, admin_id: str, offset: int, limit: int
    ) -> AuditedCallPage:
        body = {"recipient": recipient, "reason": reason, "offset": offset, "limit": limit}
        return await self._send("POST", "/search", _PAGE, admin_id=admin_id, json=body)

    async def open_call(self, call_id: str, *, reason: str, admin_id: str) -> OpenedCall:
        path = f"/{quote(call_id, safe='')}/open"
        return await self._send("POST", path, _CALL, admin_id=admin_id, json={"reason": reason})

    async def _send(
        self, method: str, path: str, answer: TypeAdapter[T], *, admin_id: str, **request: Any
    ) -> T:
        return await self._requests.send(
            method,
            path,
            answer,
            token=lambda: self._tokens.issue_for_audit(user_id=admin_id),
            **request,
        )
