"""
Switches sends off and on again, for administrators (/admin/send-switches). The
MCP gateway keeps the switches, checks the administrator's role again, records
every change with its reason, and refuses the sends.
"""

from __future__ import annotations

from typing import Protocol

from core.dto.clients.send_switches import SendSwitchesDTO
from core.exceptions.mcp import SendSwitchesUnavailableError


class SendSwitchesPort(Protocol):
    async def state(self, *, admin_id: str) -> SendSwitchesDTO: ...

    async def change(
        self, *, server: str | None, tool: str | None, blocked: bool, reason: str, admin_id: str
    ) -> SendSwitchesDTO: ...


class SendSwitchesService:
    def __init__(self, *, switches: SendSwitchesPort | None) -> None:
        self._switches = switches

    async def state(self, *, admin_id: str) -> SendSwitchesDTO:
        return await self._on().state(admin_id=admin_id)

    async def change(
        self, *, server: str | None, tool: str | None, blocked: bool, reason: str, admin_id: str
    ) -> SendSwitchesDTO:
        return await self._on().change(
            server=server, tool=tool, blocked=blocked, reason=reason, admin_id=admin_id
        )

    def _on(self) -> SendSwitchesPort:
        if self._switches is None:
            raise SendSwitchesUnavailableError(
                "The MCP gateway is off, so there are no send switches."
            )
        return self._switches
