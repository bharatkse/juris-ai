"""servers.yaml: what ships, and what is refused at load."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from mcp_gateway.config import DEFAULT_REGISTRY_PATH, GatewaySettings
from mcp_gateway.errors import UnknownServerError, UnknownToolError
from mcp_gateway.registry.loader import load_registry
from mcp_gateway.registry.models import ToolAccess


def _server(**changes: Any) -> dict[str, Any]:
    server = {
        "name": "one",
        "url": "http://one/mcp",
        "sandbox": True,
        "internal": True,
        "tools": [{"name": "tool", "sha256": "0" * 64}],
        **changes,
    }
    return {name: value for name, value in server.items() if value is not None}


def _write(path: Path, *servers: dict[str, Any]) -> Path:
    path.write_text(yaml.safe_dump({"servers": list(servers)}))
    return path


def test_the_sandbox_and_gmail_are_registered_and_marked() -> None:
    registry = load_registry(DEFAULT_REGISTRY_PATH)

    server, gmail = registry.servers()
    assert (gmail.name, gmail.integration, gmail.sandbox) == ("google-gmail", "gmail", False)
    assert [(tool.name, tool.access) for tool in gmail.tools] == [
        ("send_message", ToolAccess.WRITE)
    ]
    assert server.name == "sandbox-messaging"
    assert server.sandbox
    assert {tool.name: tool.access for tool in server.tools} == {
        "send_message": ToolAccess.WRITE,
        "chat_postMessage": ToolAccess.WRITE,
    }
    with pytest.raises(UnknownServerError):
        registry.server("gmail")
    with pytest.raises(UnknownToolError):
        registry.tool("sandbox-messaging", "other")


def test_unclassified_tool_is_a_write(tmp_path: Path) -> None:
    registry = load_registry(_write(tmp_path / "s.yaml", _server()))
    assert registry.tool("one", "tool").access is ToolAccess.WRITE


@pytest.mark.parametrize(
    "servers",
    [
        [_server(sandbox=None)],
        [_server(name="../other")],
        [_server(tools=[{"name": "tool"}])],
        [_server(tools=[{"name": "tool", "sha256": "abc"}])],
        [_server(unknown_field=1)],
        [_server(), _server()],
        [_server(tools=[{"name": "tool", "sha256": "0" * 64}] * 2)],
    ],
    ids=["no_sandbox_mark", "bad_name", "no_hash", "bad_hash", "typo", "twice", "tool_twice"],
)
def test_bad_registry_is_refused(tmp_path: Path, servers: list[dict[str, Any]]) -> None:
    with pytest.raises(ValueError):
        load_registry(_write(tmp_path / "s.yaml", *servers))


def test_url_override_needs_a_registered_name(tmp_path: Path) -> None:
    registry = load_registry(_write(tmp_path / "s.yaml", _server()))
    assert registry.with_urls({"one": "http://two/mcp"}).server("one").url == "http://two/mcp"
    with pytest.raises(ValueError, match="typo"):
        registry.with_urls({"typo": "http://two/mcp"})


def test_settings_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MCP_GATEWAY_JWKS_URL", "http://api:8000/jwks.json")
    with pytest.raises(ValidationError, match="ENVIRONMENT"):
        GatewaySettings()  # type: ignore[call-arg]

    monkeypatch.setenv("MCP_GATEWAY_ENVIRONMENT", "staging")
    monkeypatch.setenv("MCP_GATEWAY_EGRESS_ALLOWLIST", "http://a:1, https://b")
    settings = GatewaySettings()  # type: ignore[call-arg]
    assert settings.EGRESS_ALLOWLIST == {"http://a:1", "https://b"}
