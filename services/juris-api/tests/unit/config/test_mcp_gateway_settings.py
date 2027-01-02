"""MCP gateway settings: off by default, and refused when half configured."""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from pydantic import ValidationError

from config.base import AppSettings
from config.mcp_gateway import MCPGatewaySettings
from config.runtime_settings import REGISTRY
from config.settings import Settings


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


def test_the_key_can_be_in_a_file_which_wins(tmp_path: Path) -> None:
    in_file = pem(ec.generate_private_key(ec.SECP256R1()))
    (tmp_path / "key").write_text(in_file)

    settings = MCPGatewaySettings(**enabled(MCP_GATEWAY_SIGNING_KEY_FILE=tmp_path / "key"))

    assert settings.signing_key is not None
    assert settings.signing_key.get_secret_value() == in_file


@pytest.mark.parametrize("name", ["MCP_GATEWAY_SIGNING_KEY_FILE", "MCP_GATEWAY_SECONDARY_KEY_FILE"])
@pytest.mark.parametrize("content", [None, "SECRET-NOT-A-KEY", ""])
def test_a_key_file_that_cannot_be_used_fails_startup(
    tmp_path: Path, name: str, content: str | None
) -> None:
    if content is not None:
        (tmp_path / "key").write_text(content)
    with pytest.raises(ValidationError, match=f"{name} is not") as error:
        MCPGatewaySettings(**enabled(**{name: tmp_path / "key"}))
    assert "SECRET-NOT-A-KEY" not in " ".join(item["msg"] for item in error.value.errors())


def test_direct_sends_are_off_by_default_and_name_origins() -> None:
    assert MCPGatewaySettings().MCP_DIRECT_SEND_ORIGINS == frozenset()
    settings = MCPGatewaySettings(MCP_DIRECT_SEND_ORIGINS="http://LOCALHOST:8020, http://sandbox/,")
    assert settings.MCP_DIRECT_SEND_ORIGINS == {"http://localhost:8020", "http://sandbox:80"}


@pytest.mark.parametrize("value", ["localhost", "*", "http://host/mcp", "http://user:pw@host"])
def test_a_direct_send_origin_must_be_one(value: str) -> None:
    with pytest.raises(ValidationError):
        MCPGatewaySettings(MCP_DIRECT_SEND_ORIGINS=value)


@pytest.mark.parametrize("environment", ["staging", "production"])
@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({}, None),
        ({"MCP_GATEWAY_SIGNING_KEY_FILE": None}, "MCP_GATEWAY_SIGNING_KEY_FILE is required"),
        ({"MCP_GATEWAY_SIGNING_KEY": "inline"}, "MCP_GATEWAY_SIGNING_KEY is for development"),
        ({"MCP_DIRECT_SEND_ORIGINS": "http://localhost:8020"}, "is for development only"),
    ],
    ids=["ok", "no_file", "inline_key", "direct_sends"],
)
def test_outside_development(
    tmp_path: Path, environment: str, changes: dict[str, Any], message: str | None
) -> None:
    key = pem(ec.generate_private_key(ec.SECP256R1()))
    (tmp_path / "key").write_text(key)
    values = enabled(
        **{"MCP_GATEWAY_SIGNING_KEY": None, "MCP_GATEWAY_SIGNING_KEY_FILE": tmp_path / "key"}
        | {name: key if value == "inline" else value for name, value in changes.items()}
    )
    if values["MCP_GATEWAY_SIGNING_KEY_FILE"] is None:
        values["MCP_GATEWAY_SIGNING_KEY"] = key
    gateway = MCPGatewaySettings(**values)

    with pytest.raises(ValidationError, match=message) if message else nullcontext():
        Settings(app=AppSettings(ENVIRONMENT=environment), mcp_gateway=gateway)


def test_not_a_runtime_setting() -> None:
    """Anyone who may edit runtime settings could otherwise turn it off."""

    assert not [key for key in map(str, REGISTRY) if "gateway" in key.lower()]
