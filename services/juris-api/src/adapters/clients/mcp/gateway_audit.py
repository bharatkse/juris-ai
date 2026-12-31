"""
Reads the MCP gateway's audit for an administrator. Every request carries its
own token, for the audit only: it can't call a tool.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import asdict
from typing import Any, Protocol, TypeVar
from urllib.parse import quote

import httpx2
from pydantic import TypeAdapter, ValidationError

from adapters.observability.logger import get_logger
from core.dto.clients.mcp_audit import AuditedCallFilter, AuditedCallPage, OpenedCall
from core.exceptions.mcp import MCPAuditUnavailableError, MCPCallNotFoundError

log = get_logger(__name__)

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
        self._url = f"{base_url}/audit/calls"
        self._tokens = tokens
        self._timeout_s = timeout_s
        self._transport_factory = transport_factory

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
        status: int | None = None
        try:
            token = await self._tokens.issue_for_audit(user_id=admin_id)
            async with (
                asyncio.timeout(self._timeout_s),
                httpx2.AsyncClient(
                    transport=self._transport_factory(),
                    timeout=self._timeout_s,
                    follow_redirects=False,
                    trust_env=False,
                ) as client,
            ):
                response = await client.request(
                    method,
                    self._url + path,
                    headers={"Authorization": f"Bearer {token}"},
                    **request,
                )
            status = response.status_code
            if status != httpx2.codes.NOT_FOUND:
                response.raise_for_status()
                return answer.validate_json(response.content)
        except (httpx2.HTTPError, TimeoutError, ValidationError, ValueError) as exc:
            # Types only: the text of these can quote what a call carried.
            log.error(
                "The MCP gateway's audit can't be read.",
                extra={
                    "operation": "mcp_audit_read",
                    "status": status,
                    "error_type": type(exc).__name__,
                },
            )
            raise MCPAuditUnavailableError() from None
        raise MCPCallNotFoundError()
