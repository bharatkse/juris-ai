"""
Request/response models for the runtime settings admin API and
GET /capabilities.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from config.runtime_settings import MAX_VALUE_CHARS


class SystemSettingResponse(BaseModel):
    key: str
    value: Any = Field(description="Effective value (masked for secrets).")
    default_value: Any = Field(description="The env/default value a reset returns to.")
    value_type: str
    description: str
    source: Literal["db", "env", "default"]
    requires_restart: bool
    locked: bool = Field(description="Pinned by RUNTIME_SETTINGS_LOCKED; can't be changed here.")
    version: int = Field(
        description="Send back on PATCH/DELETE (optimistic locking); 0: no stored value."
    )
    is_secret: bool
    choices: list[str] = []
    minimum: float | None = None
    maximum: float | None = None
    updated_by: str | None = None
    updated_at: datetime | None = None


class UpdateSystemSettingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: Any
    version: int = Field(
        ge=0, description="The version last read; 0 when the key has no stored value."
    )

    @field_validator("value")
    @classmethod
    def _bounded(cls, value: Any) -> Any:
        if len(json.dumps(value, default=str)) > MAX_VALUE_CHARS:
            raise ValueError(f"value is longer than {MAX_VALUE_CHARS} characters")
        return value


class TestLocalLLMRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str | None = Field(default=None, max_length=512)
    model: str | None = Field(default=None, max_length=256)


class TestLocalLLMResponse(BaseModel):
    reachable: bool
    model_available: bool
    latency_ms: int | None
    error: str | None


class CapabilitiesResponse(BaseModel):
    rag: Literal["enabled", "initializing", "unavailable", "disabled"]
    routing_provider: Literal["default", "local"]
    answer_provider: str = Field(
        description="The provider of the llm.query role, which writes the answers."
    )
    memory: bool
    can_manage_settings: bool = Field(
        description=(
            "The user may manage settings, keys and usage: the one field the web client "
            "gates every admin section on."
        )
    )
    llm_user_overrides: bool = Field(
        description="Users may add their own models and pick them per LLM role (GET /me/settings/llm)."
    )
    conversation_purge_days: int | None = Field(
        description=(
            "Days after which a deleted conversation is deleted for good; left out when that "
            "isn't promised (purging is off or not confirmed on this database)."
        )
    )
