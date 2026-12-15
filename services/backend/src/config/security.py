from __future__ import annotations

import base64
import binascii

from pydantic import Field, SecretStr, field_validator, model_validator

from config.base import BaseAppSettings
from core.constants import (
    DEFAULT_JWT_ACCESS_TOKEN_EXPIRE_MINUTES,
    DEFAULT_REFRESH_TOKEN_TTL_SECONDS,
)
from core.enums import CacheBackendEnum, JWTAlgorithmEnum


def _decode_master_key(value: SecretStr) -> bytes:
    """32 bytes from base64, or ValueError (whose text never includes the key)."""

    try:
        raw = base64.b64decode(value.get_secret_value(), validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("must be base64 (`openssl rand -base64 32`).") from None
    if len(raw) != 32:
        raise ValueError("must decode to exactly 32 bytes (AES-256).")
    return raw


def _pem(value: SecretStr) -> str:
    """A PEM from env, where newlines are often written as \\n."""

    return value.get_secret_value().replace("\\n", "\n").strip()


class SecuritySettings(BaseAppSettings):
    """Cryptographic secrets, JWT tokens, and Cache setup."""

    SECRET_KEY: str | None = Field(
        default=None,
        description="Application secret key used for signing JWTs and sessions.",
    )

    JWT_ALGORITHM: str = JWTAlgorithmEnum.HS256
    access_token_expire_minutes: int = DEFAULT_JWT_ACCESS_TOKEN_EXPIRE_MINUTES
    REFRESH_TOKEN_TTL: int = Field(
        default=DEFAULT_REFRESH_TOKEN_TTL_SECONDS,
        description="Refresh-token lifetime in seconds; each rotation starts a new one.",
    )
    JWT_SECRET_KEY: SecretStr

    # TEMPORARY, until role-based settings UI exists: every signed-in user
    # passes the manage_settings check (application/authorization/
    # settings_access.py), so anyone can change shared settings and keys and
    # see every user's usage. Set false once roles gate the settings UI.
    # Refused with ENVIRONMENT=production (config/settings.py).
    SETTINGS_OPEN_TO_ALL_USERS: bool = True

    # Cache
    CACHE_BACKEND: CacheBackendEnum = CacheBackendEnum.REDIS
    CACHE_TTL: int = 3600
    CACHE_MAX_SIZE: int = 1000

    # REDIS_HOST/REDIS_PORT, not a single REDIS_URL field -- same
    # host/port composition pattern as DatabaseSettings.DB_HOST/
    # DB_PORT below, and what setup.sh's normalize_local_endpoint()
    # already writes into REDIS_HOST (localhost -> "redis", the
    # compose service name, for a local Docker install; see
    # configure_local_dependency_endpoints()). A prior version of this
    # field was a static `REDIS_URL: str = "redis://localhost:6379/0"`
    # that nothing ever overrode -- REDIS_HOST/REDIS_PORT existed in
    # env.example and setup.sh's own bookkeeping, but pydantic-settings
    # (extra="ignore") silently dropped them since neither matched a
    # declared field name, so every container always connected to
    # "localhost", which inside the api container is the container
    # itself, not the redis service -- broke any request that touched
    # the cache (guardrail/RAG-judge/embedding memoization), silently
    # in dev (redis's published host port made a non-containerized
    # `localhost:6379` connection accidentally work) and loudly in the
    # containerized release stack.
    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379

    @field_validator("REDIS_PORT")
    @classmethod
    def validate_redis_port(cls, value: int) -> int:
        if not (1 <= value <= 65535):
            raise ValueError("REDIS_PORT must be between 1 and 65535.")
        return value

    @property
    def REDIS_URL(self) -> str:
        return f"redis://{self.REDIS_HOST}:{self.REDIS_PORT}/0"

    # TTL specifically for LLM-judge/embedding memoization
    # (wiring/factories/cache.py) -- deliberately separate from
    # CACHE_TTL above (a shorter, generic default not tailored to this
    # use case). Judge/embedding outputs for a given input don't
    # logically expire; 7 days is a predictable operational bound
    # rather than the real eviction mechanism -- Redis's own
    # `--maxmemory 256mb --maxmemory-policy allkeys-lru`
    # (deploy/docker/docker-compose.yml) does the actual bounding.
    CACHE_TTL_SECONDS: int = 604_800

    # Provider API keys stored from the web app (llm_provider_settings)
    # are sealed with AES-256-GCM under this master key: base64 of 32
    # random bytes (`openssl rand -base64 32`). Unset: keys come from env
    # only, and startup fails if the table already holds rows. Each row
    # records the key version it was sealed with; to rotate, move the old
    # key to the PREVIOUS_* pair, set a new one with a higher version, and
    # run `make llm-credentials-rotate` (docs/configuration.md).
    LLM_CREDENTIALS_MASTER_KEY: SecretStr | None = None
    LLM_CREDENTIALS_KEY_VERSION: int = Field(default=1, ge=1)
    LLM_CREDENTIALS_PREVIOUS_MASTER_KEY: SecretStr | None = None
    LLM_CREDENTIALS_PREVIOUS_KEY_VERSION: int | None = Field(default=None, ge=1)

    # The browser encrypts a provider API key to this RSA key (RSA-OAEP,
    # SHA-256, 3072 bits or more) before sending it, on top of TLS: PEM
    # (PKCS#8 or PKCS#1), newlines as real newlines or as \n. The public
    # half is served with its kid (GET /admin/settings/llm/credential-key).
    # Unset: keys can't be set from the admin UI. To rotate, move the old
    # key and kid to the PREVIOUS_* pair: a browser holding the old public
    # key can still send for a while. docs/configuration.md "Provider API keys".
    CREDENTIAL_TRANSPORT_PRIVATE_KEY: SecretStr | None = None
    CREDENTIAL_TRANSPORT_KID: str = Field(default="t1", pattern=r"^[A-Za-z0-9._-]{1,32}$")
    CREDENTIAL_TRANSPORT_PREVIOUS_PRIVATE_KEY: SecretStr | None = None
    CREDENTIAL_TRANSPORT_PREVIOUS_KID: str | None = Field(
        default=None, pattern=r"^[A-Za-z0-9._-]{1,32}$"
    )

    @field_validator("LLM_CREDENTIALS_MASTER_KEY", "LLM_CREDENTIALS_PREVIOUS_MASTER_KEY")
    @classmethod
    def validate_master_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            _decode_master_key(value)
        return value

    @model_validator(mode="after")
    def validate_master_key_versions(self) -> SecuritySettings:
        previous = self.LLM_CREDENTIALS_PREVIOUS_MASTER_KEY
        if previous is not None and self.LLM_CREDENTIALS_MASTER_KEY is None:
            raise ValueError(
                "LLM_CREDENTIALS_PREVIOUS_MASTER_KEY needs LLM_CREDENTIALS_MASTER_KEY."
            )
        if (previous is None) != (self.LLM_CREDENTIALS_PREVIOUS_KEY_VERSION is None):
            raise ValueError(
                "LLM_CREDENTIALS_PREVIOUS_MASTER_KEY and LLM_CREDENTIALS_PREVIOUS_KEY_VERSION "
                "are set together."
            )
        if self.LLM_CREDENTIALS_PREVIOUS_KEY_VERSION == self.LLM_CREDENTIALS_KEY_VERSION:
            raise ValueError(
                "LLM_CREDENTIALS_PREVIOUS_KEY_VERSION must differ from LLM_CREDENTIALS_KEY_VERSION."
            )
        return self

    @model_validator(mode="after")
    def validate_transport_keys(self) -> SecuritySettings:
        previous = self.CREDENTIAL_TRANSPORT_PREVIOUS_PRIVATE_KEY
        if previous is not None and self.CREDENTIAL_TRANSPORT_PRIVATE_KEY is None:
            raise ValueError(
                "CREDENTIAL_TRANSPORT_PREVIOUS_PRIVATE_KEY needs CREDENTIAL_TRANSPORT_PRIVATE_KEY."
            )
        if (previous is None) != (self.CREDENTIAL_TRANSPORT_PREVIOUS_KID is None):
            raise ValueError(
                "CREDENTIAL_TRANSPORT_PREVIOUS_PRIVATE_KEY and CREDENTIAL_TRANSPORT_PREVIOUS_KID "
                "are set together."
            )
        if self.CREDENTIAL_TRANSPORT_PREVIOUS_KID == self.CREDENTIAL_TRANSPORT_KID:
            raise ValueError(
                "CREDENTIAL_TRANSPORT_PREVIOUS_KID must differ from CREDENTIAL_TRANSPORT_KID."
            )
        return self

    @property
    def credential_transport_keys(self) -> dict[str, str]:
        """Transport private keys (PEM) by kid: the current one, and the previous if set."""

        keys: dict[str, str] = {}
        if self.CREDENTIAL_TRANSPORT_PRIVATE_KEY is not None:
            keys[self.CREDENTIAL_TRANSPORT_KID] = _pem(self.CREDENTIAL_TRANSPORT_PRIVATE_KEY)
        if (
            self.CREDENTIAL_TRANSPORT_PREVIOUS_PRIVATE_KEY is not None
            and self.CREDENTIAL_TRANSPORT_PREVIOUS_KID is not None
        ):
            keys[self.CREDENTIAL_TRANSPORT_PREVIOUS_KID] = _pem(
                self.CREDENTIAL_TRANSPORT_PREVIOUS_PRIVATE_KEY
            )
        return keys

    @property
    def llm_credential_master_keys(self) -> dict[int, bytes]:
        """Master key bytes by version: the current key, and the previous one if set."""

        keys: dict[int, bytes] = {}
        if self.LLM_CREDENTIALS_MASTER_KEY is not None:
            keys[self.LLM_CREDENTIALS_KEY_VERSION] = _decode_master_key(
                self.LLM_CREDENTIALS_MASTER_KEY
            )
        if (
            self.LLM_CREDENTIALS_PREVIOUS_MASTER_KEY is not None
            and self.LLM_CREDENTIALS_PREVIOUS_KEY_VERSION is not None
        ):
            keys[self.LLM_CREDENTIALS_PREVIOUS_KEY_VERSION] = _decode_master_key(
                self.LLM_CREDENTIALS_PREVIOUS_MASTER_KEY
            )
        return keys

    @field_validator("REFRESH_TOKEN_TTL")
    @classmethod
    def validate_refresh_token_ttl(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("REFRESH_TOKEN_TTL must be greater than zero.")
        return value

    @field_validator("CACHE_TTL", "CACHE_TTL_SECONDS")
    @classmethod
    def validate_cache_ttl(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("CACHE_TTL must be greater than zero.")
        return value

    @property
    def redis_enabled(self) -> bool:
        return self.CACHE_BACKEND is CacheBackendEnum.REDIS

    @property
    def jwt_secret_key(self) -> str:
        return self.JWT_SECRET_KEY.get_secret_value()
