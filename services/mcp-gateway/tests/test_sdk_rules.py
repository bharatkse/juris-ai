"""Rules about the MCP SDK that nothing else would notice being broken."""

from __future__ import annotations

from importlib.metadata import version
from pathlib import Path

SERVICE = Path(__file__).parents[1]


def test_the_sdk_version_is_the_reviewed_one() -> None:
    """The header checks live in the SDK: read its source again before moving this."""

    assert version("mcp") == "2.2.0"
    assert 'mcp = "2.2.0"' in (SERVICE / "pyproject.toml").read_text()


def test_private_sdk_http_helpers_are_not_used() -> None:
    """They follow redirects, which would go around the egress allowlist."""

    for path in (SERVICE / "src").rglob("*.py"):
        assert "_httpx_utils" not in path.read_text(), path
