"""
The tools of one of Google's MCP servers, compared with the reviewed ones
before a call. Asking for them needs a user's token and counts as a request.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Callable

from mcp.types import Tool

from mcp_gateway.connections.budget import RequestBudget
from mcp_gateway.errors import ToolQuarantinedError
from mcp_gateway.registry.models import ToolEntry
from mcp_gateway.registry.schema_hash import tool_schema_hash
from mcp_gateway.vendors.google.client import GoogleMcpClient

logger = logging.getLogger(__name__)


class CheckedTools:
    def __init__(
        self,
        *,
        server: str,
        client: GoogleMcpClient,
        budget: RequestBudget,
        ttl_s: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._server = server
        self._client = client
        self._budget = budget
        self._ttl_s = ttl_s
        self._clock = clock
        self._tools: dict[str, Tool] = {}
        self._until = 0.0
        self._lock = asyncio.Lock()

    def known(self) -> dict[str, Tool]:
        """As last checked for a call. Nobody else makes us ask."""

        return dict(self._tools) if self._clock() < self._until else {}

    async def check(self, tool: ToolEntry, access_token: str) -> None:
        """ToolQuarantinedError, or a GatewayError if it can't be checked."""

        async with self._lock:
            if self._clock() >= self._until:
                await self._budget.reserve(f"tools:{uuid.uuid4().hex}")
                listed = await self._client.list_tools(access_token)
                names = [live.name for live in listed]
                self._tools = {live.name: live for live in listed if names.count(live.name) == 1}
                self._until = self._clock() + self._ttl_s
            live_tool = self._tools.get(tool.name)
        live = tool_schema_hash(live_tool) if live_tool is not None else None
        if live != tool.sha256:
            logger.error(
                "Tool quarantined: its live definition does not match the registry.",
                extra={"fields": {"server": self._server, "tool": tool.name, "live_sha256": live}},
            )
            raise ToolQuarantinedError
