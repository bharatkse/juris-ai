"""
MCP gateway settings (services/mcp-gateway).

Environment variables only, deliberately not runtime settings: those can be
edited in the UI, and this decides whether tool calls are checked at all.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from pydantic import Field, SecretStr, field_validator, model_validator

from config.base import BaseAppSettings

# MCP servers the application calls, by the name its tools use
# (wiring/factories/mcp.py). Only these can be routed.
ROUTABLE_MCP_SERVERS = frozenset({"gmail", "slack"})

# How long a gateway client waits for the tool list it may need before a call.
TOOL_LIST_TIMEOUT_S = 5.0

# Around one approved send, for checking its approval and closing connections.
_SEND_OVERHEAD_S = 5.0

# Added to the send limit before an unfinished send is shown as unknown, for
# storing its result.
_SENDING_MARGIN_S = 10.0

# Same rule as the gateway's registry (mcp_gateway/registry/models.py).
_GATEWAY_SERVER_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")


def load_signing_key(pem: SecretStr) -> ec.EllipticCurvePrivateKey:
    """
    Parse a P-256 private key. A one-line value with literal ``\\n`` is
    accepted, which is how a PEM fits in an env file. The error never
    includes the value.
    """

    text = pem.get_secret_value().replace("\\n", "\n").strip()
    try:
        key = load_pem_private_key(text.encode(), password=None)
    except (TypeError, ValueError):
        raise ValueError("not a readable, unencrypted PEM private key") from None
    if not isinstance(key, ec.EllipticCurvePrivateKey) or key.curve.name != "secp256r1":
        raise ValueError("not a P-256 (prime256v1) key")
    return key


def _key_from(file: Path | None, value: SecretStr | None) -> SecretStr | None:
    """The file wins. ValueError if it can't be read; never its text."""

    if file is None:
        return value
    try:
        return SecretStr(file.read_text())
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"not a readable file ({type(exc).__name__})") from None


class MCPGatewaySettings(BaseAppSettings):
    """Routing to the gateway, and the tokens it is called with."""

    MCP_GATEWAY_ENABLED: bool = False
    # Without a path, e.g. http://mcp-gateway:8010.
    MCP_GATEWAY_URL: str | None = None
    # Which server names go through the gateway, and to which of its
    # servers: {"gmail": "sandbox-messaging"}. A name left out
    # can't be called at all. No default: one could divert real mail.
    MCP_GATEWAY_ROUTES: dict[str, str] = Field(default_factory=dict)
    # For one whole call; longer than the gateway's own upstream timeouts, so
    # its answer ("failed" or "outcome unknown") arrives first.
    MCP_GATEWAY_TIMEOUT_S: float = Field(default=60, gt=0)

    # P-256 private key (PEM) that signs the tokens, and with them the users'
    # approvals; nothing else: not JWT_SECRET_KEY, which signs the users' own
    # tokens. In a file (a Docker secret); the variable without _FILE is for
    # development and testing only.
    MCP_GATEWAY_SIGNING_KEY_FILE: Path | None = None
    MCP_GATEWAY_SIGNING_KEY: SecretStr | None = None
    # A second key that is published but not used to sign, for rotation.
    MCP_GATEWAY_SECONDARY_KEY_FILE: Path | None = None
    MCP_GATEWAY_SECONDARY_KEY: SecretStr | None = None
    MCP_GATEWAY_TOKEN_ISSUER: str = Field(default="juris-api", min_length=1)
    MCP_GATEWAY_TOKEN_TTL_S: int = Field(default=60, ge=10, le=300)

    @field_validator(
        "MCP_GATEWAY_SIGNING_KEY_FILE",
        "MCP_GATEWAY_SIGNING_KEY",
        "MCP_GATEWAY_SECONDARY_KEY_FILE",
        "MCP_GATEWAY_SECONDARY_KEY",
        mode="before",
    )
    @classmethod
    def empty_is_unset(cls, value: Any) -> Any:
        return None if value == "" else value

    @property
    def signing_key(self) -> SecretStr | None:
        return _key_from(self.MCP_GATEWAY_SIGNING_KEY_FILE, self.MCP_GATEWAY_SIGNING_KEY)

    @property
    def secondary_key(self) -> SecretStr | None:
        return _key_from(self.MCP_GATEWAY_SECONDARY_KEY_FILE, self.MCP_GATEWAY_SECONDARY_KEY)

    @property
    def approved_send_limit_s(self) -> float:
        """
        The longest an approved send may take;
        HitlResumeService stops waiting after it.
        """

        return self.MCP_GATEWAY_TIMEOUT_S + TOOL_LIST_TIMEOUT_S + _SEND_OVERHEAD_S

    @property
    def sending_shown_s(self) -> float:
        """How long a claimed send without a result counts as still sending."""

        return self.approved_send_limit_s + _SENDING_MARGIN_S

    @model_validator(mode="after")
    def validate_when_enabled(self) -> MCPGatewaySettings:
        """Refuse to start half configured, in every environment."""

        if not self.MCP_GATEWAY_ENABLED:
            return self

        if not self.MCP_GATEWAY_URL:
            raise ValueError("MCP_GATEWAY_ENABLED=true needs MCP_GATEWAY_URL.")
        if not self.MCP_GATEWAY_ROUTES:
            raise ValueError(
                "MCP_GATEWAY_ENABLED=true needs MCP_GATEWAY_ROUTES, "
                'e.g. {"gmail": "sandbox-messaging"}.'
            )
        if unknown := sorted(set(self.MCP_GATEWAY_ROUTES) - ROUTABLE_MCP_SERVERS):
            raise ValueError(
                f"MCP_GATEWAY_ROUTES names unknown MCP servers: {', '.join(unknown)}. "
                f"Known: {', '.join(sorted(ROUTABLE_MCP_SERVERS))}."
            )
        for target in self.MCP_GATEWAY_ROUTES.values():
            if not _GATEWAY_SERVER_NAME.fullmatch(target):
                raise ValueError(f"MCP_GATEWAY_ROUTES has an invalid gateway server: {target!r}.")

        keys = {}
        for name in ("signing_key", "secondary_key"):
            variable = f"MCP_GATEWAY_{name.upper()}"
            if getattr(self, f"{variable}_FILE") is not None:
                variable = f"{variable}_FILE"
            try:
                keys[name] = getattr(self, name)
                if keys[name] is not None:
                    load_signing_key(keys[name])
            except ValueError as exc:
                raise ValueError(f"{variable} is {exc}.") from None
        if keys["signing_key"] is None:
            raise ValueError(
                "MCP_GATEWAY_ENABLED=true needs MCP_GATEWAY_SIGNING_KEY_FILE "
                "(or MCP_GATEWAY_SIGNING_KEY in development)."
            )
        return self
