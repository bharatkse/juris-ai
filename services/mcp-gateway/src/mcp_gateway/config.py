"""
Gateway settings, from environment variables only (prefix ``MCP_GATEWAY_``).
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Annotated

from pydantic import AnyHttpUrl, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

DEFAULT_REGISTRY_PATH = Path(__file__).parent / "registry" / "servers.yaml"


class Environment(StrEnum):
    """Same values as the backend's ENVIRONMENT."""

    DEVELOPMENT = "development"
    TESTING = "testing"
    STAGING = "staging"
    PRODUCTION = "production"


class GatewaySettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MCP_GATEWAY_", extra="ignore", frozen=True)

    # Required: a gateway that guessed its environment could treat
    # production as development and let sandbox servers run there.
    ENVIRONMENT: Environment

    # Where callers reach this gateway; used in the 401 metadata links.
    PUBLIC_URL: AnyHttpUrl = AnyHttpUrl("http://localhost:8010")

    # --- Caller tokens (issued by juris-api) ---
    JWKS_URL: AnyHttpUrl
    ISSUER: str = Field(default="juris-api", min_length=1)
    AUDIENCE: str = Field(default="mcp-gateway", min_length=1)
    JWKS_TTL_S: float = Field(default=300, gt=0)
    # How long fetched keys stay usable when the JWKS endpoint is down.
    JWKS_MAX_STALE_S: float = Field(default=900, gt=0)
    # At most one refetch per interval, however many unknown kids arrive.
    JWKS_MIN_REFETCH_S: float = Field(default=30, gt=0)
    JWKS_TIMEOUT_S: float = Field(default=3, gt=0)

    # --- Registry and outbound calls ---
    REGISTRY_PATH: Path = DEFAULT_REGISTRY_PATH
    # Origins the gateway may call, comma separated. Empty allows nothing.
    EGRESS_ALLOWLIST: Annotated[frozenset[str], NoDecode] = frozenset()
    # Per-environment address of a registered server: {"name": "url"}.
    UPSTREAM_URLS: dict[str, str] = Field(default_factory=dict)
    # Connect, handshake and tools/list.
    UPSTREAM_CONNECT_TIMEOUT_S: float = Field(default=5, gt=0)
    UPSTREAM_CALL_TIMEOUT_S: float = Field(default=20, gt=0)
    # Extra attempts for a read. Writes are never retried.
    UPSTREAM_READ_RETRIES: int = Field(default=1, ge=0, le=3)
    # How long a server's live tool list is trusted before the next check.
    TOOL_CACHE_TTL_S: float = Field(default=30, gt=0)
    # How long a failed tool list is remembered.
    TOOL_CACHE_FAILURE_TTL_S: float = Field(default=5, gt=0)

    # --- Sends ---
    # Refuses every write, whatever the stored switches say and without asking
    # the database: for a restore, or a leaked key (README.md, "Stopping sends").
    BLOCK_WRITES: bool = False

    # --- Gmail through Google's MCP server (README.md, "Gmail"). Off unless
    # its server is enabled here; then everything below is required.
    # Real servers that writes may go to in this environment, comma separated.
    ENABLED_SERVERS: Annotated[frozenset[str], NoDecode] = frozenset()
    # Who can be written to through a real server: whole addresses, comma
    # separated. Empty: nobody.
    RECIPIENT_ALLOWLIST: Annotated[frozenset[str], NoDecode] = frozenset()
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET_FILE: Path | None = None
    GOOGLE_CLIENT_SECRET: SecretStr | None = None
    # Where Google sends the browser back to, exactly as registered there.
    GOOGLE_REDIRECT_URI: str = ""
    # Encrypts refresh tokens, open questions and vendors' error details.
    CONNECTION_KEYS_FILE: Path | None = None
    CONNECTION_KEYS: SecretStr | None = None
    # Requests to Google's MCP server in any 24 hours, all users together. The
    # free tier allows 5,000 a day.
    GOOGLE_REQUEST_BUDGET: int = Field(default=4500, ge=2, le=5000)
    GOOGLE_TOOL_CACHE_TTL_S: float = Field(default=3600, gt=0)
    GOOGLE_TIMEOUT_S: float = Field(default=10, gt=0, le=60)
    GOOGLE_AUTHORIZE_URL: str = "https://accounts.google.com/o/oauth2/v2/auth"
    GOOGLE_TOKEN_URL: str = "https://oauth2.googleapis.com/token"
    GOOGLE_REVOKE_URL: str = "https://oauth2.googleapis.com/revoke"
    GOOGLE_KEYS_URL: str = "https://www.googleapis.com/oauth2/v3/certs"

    # --- Audit (README.md "Audit"). Every call is recorded before it runs, so
    # all of these are required; audit/keys.py says which one is missing.
    # Each secret comes from a file (a Docker secret). The variable without
    # _FILE is for development and testing only.
    AUDIT_DATABASE_URL_FILE: Path | None = None
    AUDIT_DATABASE_URL: SecretStr | None = None
    # For erasing and reading: another role, which the call path never uses.
    AUDIT_OPERATOR_DATABASE_URL_FILE: Path | None = None
    AUDIT_OPERATOR_DATABASE_URL: SecretStr | None = None
    # Encrypts arguments and results.
    AUDIT_CONTENT_KEYS_FILE: Path | None = None
    AUDIT_CONTENT_KEYS: SecretStr | None = None
    # Hashes recipients, to find calls by recipient.
    AUDIT_INDEX_KEYS_FILE: Path | None = None
    AUDIT_INDEX_KEYS: SecretStr | None = None
    # Ties each record to the one before.
    AUDIT_CHAIN_KEYS_FILE: Path | None = None
    AUDIT_CHAIN_KEYS: SecretStr | None = None
    # Records wait here, encrypted, while the database is away. Must outlive
    # the container and be shared by the gateway processes of one machine.
    AUDIT_OUTBOX_DIR: Path | None = None
    AUDIT_OUTBOX_MAX_MB: int = Field(default=64, ge=1)
    # Longest wait for one record to be saved.
    AUDIT_SAVE_TIMEOUT_S: float = Field(default=2, gt=0, le=10)
    AUDIT_REPLAY_INTERVAL_S: float = Field(default=5, gt=0)
    # Arguments, results and recipients are erased this long after the call
    # was received. Who called which tool, when and with what outcome stays.
    # Not above the API's CONVERSATION_PURGE_DAYS.
    AUDIT_RETENTION_DAYS: int = Field(default=30, ge=1, le=3650)
    AUDIT_ERASE_INTERVAL_S: float = Field(default=3600, gt=0)
    # Largest arguments or result of one call.
    AUDIT_MAX_CONTENT_KB: int = Field(default=1024, ge=1)

    LOG_LEVEL: str = "INFO"

    @field_validator("EGRESS_ALLOWLIST", "ENABLED_SERVERS", "RECIPIENT_ALLOWLIST", mode="before")
    @classmethod
    def _split(cls, value: object) -> object:
        if isinstance(value, str):
            return frozenset(item.strip() for item in value.split(",") if item.strip())
        return value
