"""MCP gateway settings: off by default, and refused when half configured."""

from __future__ import annotations

from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from pydantic import ValidationError

from config.mcp_gateway import MCPGatewaySettings
from config.runtime_settings import REGISTRY


def pem(key: Any) -> str:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


def enabled(**changes: Any) -> dict[str, Any]:
    return {
        "MCP_GATEWAY_ENABLED": True,
        "MCP_GATEWAY_URL": "http://gateway:8010",
        "MCP_GATEWAY_ROUTES": {"gmail": "sandbox-messaging"},
        "MCP_GATEWAY_SIGNING_KEY": pem(ec.generate_private_key(ec.SECP256R1())),
        **changes,
    }


def test_off_by_default_and_needs_nothing() -> None:
    settings = MCPGatewaySettings()

    assert settings.MCP_GATEWAY_ENABLED is False
    assert settings.MCP_GATEWAY_ROUTES == {}


def test_a_one_line_key_with_literal_newlines_is_accepted() -> None:
    key = pem(ec.generate_private_key(ec.SECP256R1())).replace("\n", "\\n")

    assert MCPGatewaySettings(**enabled(MCP_GATEWAY_SIGNING_KEY=key)).MCP_GATEWAY_ENABLED


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"MCP_GATEWAY_SIGNING_KEY": None}, "needs MCP_GATEWAY_SIGNING_KEY"),
        ({"MCP_GATEWAY_SIGNING_KEY": "SECRET-NOT-A-KEY"}, "MCP_GATEWAY_SIGNING_KEY is not"),
        (
            {"MCP_GATEWAY_SIGNING_KEY": pem(ec.generate_private_key(ec.SECP384R1()))},
            "not a P-256",
        ),
        (
            {"MCP_GATEWAY_SIGNING_KEY": pem(rsa.generate_private_key(65537, 2048))},
            "not a P-256",
        ),
        ({"MCP_GATEWAY_SECONDARY_KEY": "SECRET-NOT-A-KEY"}, "MCP_GATEWAY_SECONDARY_KEY is not"),
        ({"MCP_GATEWAY_URL": None}, "needs MCP_GATEWAY_URL"),
        ({"MCP_GATEWAY_ROUTES": {}}, "needs MCP_GATEWAY_ROUTES"),
        ({"MCP_GATEWAY_ROUTES": {"gmial": "sandbox-messaging"}}, "unknown MCP servers: gmial"),
        ({"MCP_GATEWAY_ROUTES": {"gmail": "../other"}}, "invalid gateway server"),
        ({"MCP_GATEWAY_TOKEN_TTL_S": 301}, "less than or equal to 300"),
    ],
)
def test_startup_is_refused(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError) as error:
        MCPGatewaySettings(**enabled(**changes))

    reasons = " ".join(item["msg"] for item in error.value.errors())
    assert message in reasons
    assert "SECRET-NOT-A-KEY" not in reasons


def test_not_a_runtime_setting() -> None:
    """Anyone who may edit runtime settings could otherwise turn it off."""

    assert not [key for key in map(str, REGISTRY) if "gateway" in key.lower()]
