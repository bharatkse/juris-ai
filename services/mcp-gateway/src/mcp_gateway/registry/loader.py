"""Loads and looks up registered servers (``servers.yaml``)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict

from mcp_gateway.errors import UnknownServerError, UnknownToolError
from mcp_gateway.registry.models import ServerEntry, ToolAccess, ToolEntry


class _RegistryFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    servers: list[ServerEntry]


class ServerRegistry:
    """Registered servers. Anything not in it does not exist."""

    def __init__(self, servers: Iterable[ServerEntry]) -> None:
        self._servers: dict[str, ServerEntry] = {}
        self._tools: dict[tuple[str, str], ToolEntry] = {}

        for server in servers:
            if server.name in self._servers:
                raise ValueError(f"MCP server '{server.name}' is registered twice.")
            if server.integration is not None and any(
                tool.access is ToolAccess.READ for tool in server.tools
            ):
                raise ValueError(f"'{server.name}' is for sending only.")
            self._servers[server.name] = server
            for tool in server.tools:
                if (server.name, tool.name) in self._tools:
                    raise ValueError(f"Tool '{tool.name}' of '{server.name}' is registered twice.")
                self._tools[server.name, tool.name] = tool

    def server(self, name: str) -> ServerEntry:
        try:
            return self._servers[name]
        except KeyError:
            raise UnknownServerError from None

    def tool(self, server: str, name: str) -> ToolEntry:
        self.server(server)
        try:
            return self._tools[server, name]
        except KeyError:
            raise UnknownToolError from None

    def servers(self) -> tuple[ServerEntry, ...]:
        return tuple(self._servers.values())

    def with_urls(self, urls: Mapping[str, str]) -> ServerRegistry:
        """The same servers at other addresses. Unknown names are refused."""

        if unknown := sorted(set(urls) - set(self._servers)):
            raise ValueError(f"No registered MCP server named: {', '.join(unknown)}.")
        return ServerRegistry(
            server.model_copy(update={"url": urls.get(server.name, server.url)})
            for server in self._servers.values()
        )


def load_registry(path: Path) -> ServerRegistry:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return ServerRegistry(_RegistryFile.model_validate(data).servers)
