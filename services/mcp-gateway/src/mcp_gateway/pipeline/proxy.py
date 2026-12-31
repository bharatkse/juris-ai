"""
Steps 4 and 6: check the tool is still the reviewed one, and call its server.
Between them the approval of a write is claimed.
"""

from __future__ import annotations

import logging
from typing import Any

from mcp.types import CallToolResult, Tool

from mcp_gateway.errors import (
    OutcomeUnknownError,
    ToolQuarantinedError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)
from mcp_gateway.registry.models import ServerEntry, ToolAccess, ToolEntry
from mcp_gateway.upstream.client import LiveToolCatalog, UpstreamClient

logger = logging.getLogger(__name__)


class Proxy:
    def __init__(
        self,
        *,
        client: UpstreamClient,
        catalog: LiveToolCatalog,
        call_timeout_s: float,
        read_retries: int,
    ) -> None:
        self._client = client
        self._catalog = catalog
        self._call_timeout_s = call_timeout_s
        self._read_retries = read_retries

    async def tools(self, server: ServerEntry) -> dict[str, Tool]:
        return await self._catalog.verified_tools(server)

    async def check(self, *, server: ServerEntry, tool: ToolEntry) -> None:
        """Always before call(). ToolQuarantinedError if the tool has changed."""

        if tool.name not in await self._catalog.verified_tools(server):
            raise ToolQuarantinedError

    async def call(
        self, *, server: ServerEntry, tool: ToolEntry, arguments: dict[str, Any]
    ) -> CallToolResult:
        """
        A read is retried a bounded number of times, then fails. A write is
        sent once, whatever happens: a lost answer is OutcomeUnknownError,
        and so is an error result, which a tool can return after it acted.
        """

        if tool.access is not ToolAccess.READ:
            result = await self._call_once(server, tool, arguments)
            if result.is_error:
                # Not its text: that is upstream content.
                logger.warning(
                    "A write answered with an error result.",
                    extra={"fields": {"server": server.name, "tool": tool.name}},
                )
                raise OutcomeUnknownError(answer=result)
            return result

        sent = False
        for _ in range(self._read_retries + 1):
            try:
                return await self._call_once(server, tool, arguments)
            except OutcomeUnknownError:
                sent = True
            except UpstreamUnavailableError:
                pass
        # "Not sent" only if that is true of every attempt.
        raise UpstreamTimeoutError if sent else UpstreamUnavailableError

    async def _call_once(
        self, server: ServerEntry, tool: ToolEntry, arguments: dict[str, Any]
    ) -> CallToolResult:
        return await self._client.call_tool(
            server, tool.name, arguments, timeout_s=self._call_timeout_s
        )
