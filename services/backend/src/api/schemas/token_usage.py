"""
Token usage and quota API schemas: GET /me/usage, the admin usage views
and GET/PUT /admin/settings/quota.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from core.models.response import Page

QuotaWindowName = Literal["daily", "weekly"]
# Which windows POST /admin/usage/users/{user_id}/reset zeroes.
QuotaResetWindow = Literal["daily", "weekly", "both"]


class QuotaMeterResponse(BaseModel):
    """One quota window: counted tokens used, the limit (null: unlimited), when it resets."""

    used: int
    limit: int | None
    resets_at: datetime


class QueryTokenUsageResponse(BaseModel):
    """One query (chat turn): its tokens, summed over its LLM calls."""

    request_id: str
    conversation_id: str | None
    total_tokens: int
    quota_tokens: int = Field(
        description="The part that counts toward the quota: remote providers on the "
        "deployment's keys."
    )
    own_key_tokens: int = Field(
        description="The part made with the user's own API key: recorded, not counted."
    )
    by_model: dict[str, int]
    created_at: datetime


class MyTokenUsageResponse(BaseModel):
    daily: QuotaMeterResponse
    weekly: QuotaMeterResponse
    today_queries: list[QueryTokenUsageResponse] = Field(
        description="Today's queries (quota time zone), newest first, at most 50."
    )
    today_query_count: int


class UserTokenTotalResponse(BaseModel):
    """One user's counted tokens in a quota window."""

    user_id: str
    email: str | None
    role: str | None
    quota_window: QuotaWindowName
    window_start: date
    tokens_used: int
    limit: int | None


class LLMCallTokenUsageResponse(BaseModel):
    """One LLM call of a query. Counts only: no prompt or answer text."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str | None
    conversation_id: str | None
    request_id: str | None
    role: str
    provider: str
    model: str
    key_source: Literal["user", "global", "env"] | None = Field(
        default=None, description="Whose API key the call used; none for local calls."
    )
    input_tokens: int | None
    output_tokens: int | None
    reasoning_tokens: int | None
    total_tokens: int | None
    status: str
    latency_ms: int
    created_at: datetime


MAX_QUOTA_ROLES = 64
MAX_QUOTA_OVERRIDES = 10_000

# Responses drop null fields (ApiResponse uses exclude_none), so in the rows
# below an absent limit means unlimited. An override row exists only for a
# window that is overridden, so "no override" and "overridden to unlimited"
# stay distinct on the wire.
_UNLIMITED = "Tokens; absent or null: unlimited."


class RoleQuotaLimitResponse(BaseModel):
    role: str
    daily_tokens: int | None = Field(default=None, description=_UNLIMITED)
    weekly_tokens: int | None = Field(default=None, description=_UNLIMITED)


class UserQuotaOverrideResponse(BaseModel):
    """One user's limit for one window, in place of their role's."""

    user_id: str
    quota_window: QuotaWindowName
    limit: int | None = Field(default=None, description=_UNLIMITED)


class QuotaSettingsResponse(BaseModel):
    """quota.limits and quota.user_overrides, each with its own version."""

    limits: list[RoleQuotaLimitResponse]
    limits_version: int = Field(description="Send back on PUT; 0: no stored value.")
    user_overrides: list[UserQuotaOverrideResponse]
    user_overrides_version: int = Field(description="Send back on PUT; 0: no stored value.")
    locked: bool = Field(description="Pinned by RUNTIME_SETTINGS_LOCKED; can't be changed here.")


class RoleQuotaLimitBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str = Field(min_length=1, max_length=64)
    daily_tokens: int | None = Field(description="null: unlimited.")
    weekly_tokens: int | None = Field(description="null: unlimited.")


class UserQuotaOverrideBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1, max_length=64)
    quota_window: QuotaWindowName
    limit: int | None = Field(description="null: unlimited.")


class UpdateQuotaSettingsRequest(BaseModel):
    """Replaces both lists whole."""

    model_config = ConfigDict(extra="forbid")

    limits: list[RoleQuotaLimitBody] = Field(
        max_length=MAX_QUOTA_ROLES, description="One row per role. Must list the member role."
    )
    limits_version: int = Field(ge=0, description="limits_version last read.")
    user_overrides: list[UserQuotaOverrideBody] = Field(
        max_length=MAX_QUOTA_OVERRIDES,
        description="One row per overridden (user, window); [] removes every override.",
    )
    user_overrides_version: int = Field(ge=0, description="user_overrides_version last read.")

    @model_validator(mode="after")
    def _unique(self) -> UpdateQuotaSettingsRequest:
        roles = [row.role for row in self.limits]
        if len(roles) != len(set(roles)):
            raise ValueError("limits lists a role twice")
        windows = [(row.user_id, row.quota_window) for row in self.user_overrides]
        if len(windows) != len(set(windows)):
            raise ValueError("user_overrides lists a user's window twice")
        return self

    def limit_values(self) -> dict[str, dict[str, int | None]]:
        """quota.limits as stored: {role: {daily_tokens, weekly_tokens}}."""

        return {
            row.role: {"daily_tokens": row.daily_tokens, "weekly_tokens": row.weekly_tokens}
            for row in self.limits
        }

    def override_values(self) -> dict[str, dict[str, int | None]]:
        """quota.user_overrides as stored: {user_id: {<window>_tokens: limit}}."""

        values: dict[str, dict[str, int | None]] = {}
        for row in self.user_overrides:
            values.setdefault(row.user_id, {})[f"{row.quota_window}_tokens"] = row.limit
        return values


class UserTokenTotalListResponse(Page[UserTokenTotalResponse]):
    """Per-user counted tokens in one quota window, most used first."""


class LLMCallTokenUsageListResponse(Page[LLMCallTokenUsageResponse]):
    """One query's LLM calls, in the order they were made."""


class QuotaWindowResetResponse(BaseModel):
    quota_window: QuotaWindowName
    window_start: date
    tokens_cleared: int = Field(description="Counted tokens the window held before the reset.")


class QuotaResetResponse(BaseModel):
    """The windows reset to 0; the per-call history is kept."""

    user_id: str
    windows: list[QuotaWindowResetResponse]
