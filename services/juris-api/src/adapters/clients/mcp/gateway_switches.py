"""Reads and changes the MCP gateway's send switches for an administrator."""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

import httpx2
from pydantic import TypeAdapter

from adapters.clients.mcp.gateway_admin import GatewayAdminRequests
from core.dto.clients.send_switches import SendSwitchesDTO
from core.exceptions.mcp import SendSwitchesUnavailableError, SendSwitchNotFoundError

_STATE = TypeAdapter(SendSwitchesDTO)


class SwitchTokens(Protocol):
    async def issue_for_switches(self, *, user_id: str) -> str:
        """Raises if the user has no role."""
        ...


class GatewaySwitchesClient:
    def __init__(
        self,
        *,
        base_url: str,
        tokens: SwitchTokens,
        timeout_s: float,
        transport_factory: Callable[[], httpx2.AsyncBaseTransport] = httpx2.AsyncHTTPTransport,
    ) -> None:
        self._tokens = tokens
        self._requests = GatewayAdminRequests(
            url=f"{base_url}/send-switches",
            timeout_s=timeout_s,
            transport_factory=transport_factory,
            operation="send_switches",
            unavailable=SendSwitchesUnavailableError,
            not_found=SendSwitchNotFoundError,
        )

    async def state(self, *, admin_id: str) -> SendSwitchesDTO:
        return await self._requests.send(
            "GET", "", _STATE, token=lambda: self._tokens.issue_for_switches(user_id=admin_id)
        )

    async def change(
        self, *, server: str | None, tool: str | None, blocked: bool, reason: str, admin_id: str
    ) -> SendSwitchesDTO:
        return await self._requests.send(
            "POST",
            "",
            _STATE,
            token=lambda: self._tokens.issue_for_switches(user_id=admin_id),
            json={"server": server, "tool": tool, "blocked": blocked, "reason": reason},
        )
