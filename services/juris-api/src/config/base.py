from __future__ import annotations

import os
from typing import Any

from dotenv import dotenv_values
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from config.version import app_version
from core.constants import DEFAULT_APP_NAME
from core.enums import EnvironmentEnum


def _env_file() -> str | None:
    """
    The dotenv file settings read under the environment: services/juris-api/.env,
    or SETTINGS_ENV_FILE's; empty means none (the unit tests, tests/conftest.py).
    Read once, when this module is imported.
    """

    return os.environ.get("SETTINGS_ENV_FILE", ".env") or None


def env_value(name: str) -> str | None:
    """
    One env var, or its line in the dotenv file, for what must be known
    before the settings are built. None when unset or empty.
    """

    env_file = _env_file()
    return os.environ.get(name) or (dotenv_values(env_file).get(name) if env_file else None) or None


class BaseAppSettings(BaseSettings):
    """Base settings class with shared environment configuration."""

    model_config = SettingsConfigDict(
        env_file=_env_file(),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
        validate_assignment=True,
    )


class AppSettings(BaseAppSettings):
    """Core server and application metadata."""

    APP_NAME: str = DEFAULT_APP_NAME
    # Env override, else the package version (config/version.py).
    APP_VERSION: str = Field(default_factory=app_version)
    ENVIRONMENT: EnvironmentEnum = EnvironmentEnum.DEVELOPMENT
    DEBUG: bool = False

    HOST: str = "0.0.0.0"
    PORT: int = 8000
    WORKERS: int = 1
    RELOAD: bool = False

    API_PREFIX: str = "/api/v1"
    ENABLE_DOCS: bool = True
    # /chat/stream sends an SSE comment (": keep-alive") after this many
    # seconds without an event, so proxies with an idle timeout (API Gateway,
    # the ALB, nginx) keep a long turn's connection open. At most 15 s.
    CHAT_STREAM_KEEPALIVE_S: float = Field(default=10.0, gt=0, le=15)
    # Browser origins allowed to call the API with credentials. Defaults to
    # the web client's dev origin (clients/web, port 3100); "*" is refused
    # while CORS_ALLOW_CREDENTIALS is on (review S9).
    CORS_ORIGINS: list[str] = [
        "http://localhost:3100",
        "http://127.0.0.1:3100",
    ]
    CORS_ALLOW_CREDENTIALS: bool = True

    # OpenTelemetry
    OTEL_TRACING: bool = False
    OTEL_EXPORTER_OTLP_ENDPOINT: str = "http://localhost:4318/v1/traces"
    # Defaults to APP_VERSION; set it only to report something else.
    OTEL_APP_VERSION: str = ""
    OTEL_EXPORTER_OTLP_PROTOCOL: str | None = None

    @property
    def is_testing(self) -> bool:
        return self.ENVIRONMENT is EnvironmentEnum.TESTING

    @property
    def is_development(self) -> bool:
        return self.ENVIRONMENT is EnvironmentEnum.DEVELOPMENT

    @model_validator(mode="before")
    @classmethod
    def default_otel_version_to_app_version(cls, data: Any) -> Any:
        if isinstance(data, dict) and not data.get("OTEL_APP_VERSION"):
            data = {**data, "OTEL_APP_VERSION": data.get("APP_VERSION") or app_version()}
        return data

    @model_validator(mode="after")
    def reject_wildcard_origin_with_credentials(self) -> AppSettings:
        if self.CORS_ALLOW_CREDENTIALS and "*" in self.CORS_ORIGINS:
            raise ValueError(
                'CORS_ORIGINS must list explicit origins: "*" cannot be '
                "combined with CORS_ALLOW_CREDENTIALS=true."
            )
        return self

    @field_validator("APP_VERSION")
    @classmethod
    def empty_version_means_unset(cls, value: str) -> str:
        # The image always sets APP_VERSION, empty for a local build.
        return value or app_version()

    @field_validator("PORT")
    @classmethod
    def validate_port(cls, value: int) -> int:
        if not (1 <= value <= 65535):
            raise ValueError("PORT must be between 1 and 65535.")
        return value
