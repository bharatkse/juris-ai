from __future__ import annotations

from functools import lru_cache
from typing import Any

from pydantic import Field, model_validator

from config.agent_policy import AgentPolicySettings
from config.base import AppSettings, BaseAppSettings
from config.compliance import ComplianceSettings
from config.conversations import ConversationSettings
from config.database import DatabaseSettings
from config.features import FeatureSettings
from config.guardrails import GuardrailSettings
from config.llm import LLMSettings
from config.logging import LoggingSettings
from config.mcp_gateway import MCPGatewaySettings
from config.rate_limit import RateLimitSettings
from config.security import SecuritySettings
from config.send_limits import SendLimitSettings
from core.enums import EnvironmentEnum
from core.quota import install_quota_exemptions


class Settings(BaseAppSettings):
    """Aggregated application settings composition."""

    app: AppSettings = Field(default_factory=AppSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    rate_limit: RateLimitSettings = Field(default_factory=RateLimitSettings)
    agent_policy: AgentPolicySettings = Field(default_factory=AgentPolicySettings)
    guardrails: GuardrailSettings = Field(default_factory=GuardrailSettings)
    compliance: ComplianceSettings = Field(default_factory=ComplianceSettings)
    conversations: ConversationSettings = Field(default_factory=ConversationSettings)
    features: FeatureSettings = Field(default_factory=FeatureSettings)
    mcp_gateway: MCPGatewaySettings = Field(default_factory=MCPGatewaySettings)

    send_limits: SendLimitSettings = Field(default_factory=SendLimitSettings)

    # --------------------------------------------------------------------------
    # Backward Compatibility Proxies
    # --------------------------------------------------------------------------
    @property
    def async_database_url(self) -> str:
        return self.database.get_async_database_url(self.app.ENVIRONMENT)

    @property
    def admin_async_database_url(self) -> str:
        return self.database.get_admin_async_database_url(self.app.ENVIRONMENT)

    @property
    def database_url(self) -> str:
        return self.database.get_sync_database_url(self.app.ENVIRONMENT)

    @property
    def langgraph_database_url(self) -> str:
        return self.database.get_langgraph_database_url()

    # --------------------------------------------------------------------------
    # Global Cross-Sectional Validator
    # --------------------------------------------------------------------------
    @model_validator(mode="after")
    def validate_feature_flags(self) -> Settings:
        """
        Fail fast on a feature-flag combination that can't work
        (config/features.py). Checked in every environment, tests included.
        """

        features = self.features
        if features.LOCAL_ROUTING_FALLBACK_TO_REMOTE and not self.llm.PLANNER_FAILOVER_PROVIDER:
            raise ValueError(
                "LOCAL_ROUTING_FALLBACK_TO_REMOTE=true needs PLANNER_FAILOVER_PROVIDER "
                "(the remote provider to fall back to); it is empty."
            )
        if not features.RAG_ENABLED and not self.llm.ALLOW_GENERAL_KNOWLEDGE:
            raise ValueError(
                "RAG_ENABLED=false needs ALLOW_GENERAL_KNOWLEDGE=true: with no library "
                "to search, every answer would be the no-sources reply."
            )
        return self

    @model_validator(mode="after")
    def validate_environment_consistency(self) -> Settings:
        if self.app.is_testing:
            return self

        env = self.app.ENVIRONMENT

        if env is EnvironmentEnum.DEVELOPMENT:
            required: dict[str, object] = {
                "SECRET_KEY": self.security.SECRET_KEY,
                "DB_HOST": self.database.DB_HOST,
                "DB_NAME": self.database.DB_NAME,
                "DB_USER": self.database.DB_USER,
                "DB_PASSWORD": self.database.DB_PASSWORD,
                # Restricted runtime role -- only required in
                # DEVELOPMENT, where get_async_database_url() actually
                # resolves to it. Local dev only; not required for
                # STAGING/PRODUCTION (get_async_database_url() doesn't
                # implement those environments at all).
                "APP_DB_USER": self.database.APP_DB_USER,
                "APP_DB_PASSWORD": self.database.APP_DB_PASSWORD,
            }
            # No provider key is required: the roles default to the local
            # model, and a key can be stored from Settings, Models.
            self._check_missing(required)

        elif env is EnvironmentEnum.STAGING:
            required = {
                "SECRET_KEY": self.security.SECRET_KEY,
                "DB_HOST": self.database.DB_HOST,
                "DB_NAME": self.database.DB_NAME,
                "DB_USER": self.database.DB_USER,
                "DB_PASSWORD": self.database.DB_PASSWORD,
            }
            self._check_missing(required)

        elif env is EnvironmentEnum.PRODUCTION:
            self._check_missing({"SECRET_KEY": self.security.SECRET_KEY})

        if env not in (EnvironmentEnum.DEVELOPMENT, EnvironmentEnum.TESTING):
            self._check_gateway_for_real_mail()

        if self.app.OTEL_TRACING:
            self._check_missing(
                {
                    "OTEL_EXPORTER_OTLP_ENDPOINT": self.app.OTEL_EXPORTER_OTLP_ENDPOINT,
                    "OTEL_APP_VERSION": self.app.OTEL_APP_VERSION,
                    "OTEL_EXPORTER_OTLP_PROTOCOL": self.app.OTEL_EXPORTER_OTLP_PROTOCOL,
                }
            )

        return self

    def _check_gateway_for_real_mail(self) -> None:
        """Outside development: the signing key in a file, and no direct sends."""

        gateway = self.mcp_gateway
        if gateway.MCP_GATEWAY_ENABLED and gateway.MCP_GATEWAY_SIGNING_KEY_FILE is None:
            raise ValueError("MCP_GATEWAY_SIGNING_KEY_FILE is required outside development.")
        for name in ("MCP_GATEWAY_SIGNING_KEY", "MCP_GATEWAY_SECONDARY_KEY"):
            if getattr(gateway, name) is not None:
                raise ValueError(f"{name} is for development only; use {name}_FILE.")
        if gateway.MCP_DIRECT_SEND_ORIGINS:
            raise ValueError("MCP_DIRECT_SEND_ORIGINS is for development only.")

    @staticmethod
    def _check_missing(fields: dict[str, Any]) -> None:
        missing = [k for k, v in fields.items() if v is None or v == ""]
        if missing:
            raise ValueError(f"Missing required settings: {', '.join(missing)}")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()


# core can't read settings: tell it which providers' calls don't count.
install_quota_exemptions(lambda: get_settings().llm.quota_exempt_providers)
