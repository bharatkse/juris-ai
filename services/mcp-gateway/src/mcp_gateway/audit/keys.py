"""The audit's three keys and its database address, from files or variables."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from juris_crypto import KeyConfigurationError, KeyRing, load_keyring, require_distinct
from pydantic import SecretStr

from mcp_gateway.config import Environment, GatewaySettings

_VARIABLES_ALLOWED = (Environment.DEVELOPMENT, Environment.TESTING)


class AuditConfigurationError(ValueError):
    """The gateway doesn't start. Names the setting, never its value."""


@dataclass(frozen=True, slots=True)
class AuditKeys:
    # Wraps each record's data key.
    content: KeyRing
    # Hashes recipients.
    index: KeyRing
    # Ties records together.
    chain: KeyRing


def load_audit_keys(settings: GatewaySettings) -> AuditKeys:
    keys = AuditKeys(
        content=load_ring(settings, "AUDIT_CONTENT_KEYS", purpose="content"),
        index=load_ring(settings, "AUDIT_INDEX_KEYS", purpose="index"),
        chain=load_ring(settings, "AUDIT_CHAIN_KEYS", purpose="chain"),
    )
    try:
        require_distinct(keys.content, keys.index, keys.chain)
    except KeyConfigurationError as exc:
        raise AuditConfigurationError(str(exc)) from None
    return keys


def load_secret(settings: GatewaySettings, name: str) -> str:
    """The text of a secret given as ``<name>_FILE`` or, in development, ``<name>``."""

    file, value = _source(settings, name)
    if file is not None:
        try:
            text = file.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError) as exc:
            raise AuditConfigurationError(
                f"MCP_GATEWAY_{name}_FILE can't be read ({type(exc).__name__})."
            ) from None
    else:
        text = value or ""
    if not text:
        raise _missing(name)
    return text


def load_ring(settings: GatewaySettings, name: str, *, purpose: str) -> KeyRing:
    file, value = _source(settings, name)
    try:
        ring = load_keyring(purpose=purpose, file=file, value=value)
    except KeyConfigurationError as exc:
        raise AuditConfigurationError(f"MCP_GATEWAY_{name}: {exc}") from None
    if ring is None:
        raise _missing(name)
    return ring


def _source(settings: GatewaySettings, name: str) -> tuple[Path | None, str | None]:
    file: Path | None = getattr(settings, f"{name}_FILE")
    secret: SecretStr | None = getattr(settings, name)
    value = secret.get_secret_value() if secret else None
    if value and settings.ENVIRONMENT not in _VARIABLES_ALLOWED:
        raise AuditConfigurationError(
            f"MCP_GATEWAY_{name} is for development only. Here, put the secret in a"
            f" file and name it in MCP_GATEWAY_{name}_FILE."
        )
    if value and file is not None:
        raise AuditConfigurationError(f"Set MCP_GATEWAY_{name} or its _FILE form, not both.")
    return file, value


def _missing(name: str) -> AuditConfigurationError:
    why = (
        "Every call is recorded, so the gateway doesn't start without its audit keys and"
        " database (README.md, Audit)."
        if name.startswith("AUDIT_")
        else "Gmail is enabled and needs it (README.md, Gmail)."
    )
    return AuditConfigurationError(f"MCP_GATEWAY_{name}_FILE is not set. {why}")
