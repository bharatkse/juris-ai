"""
Request/response models for the LLM settings APIs: the admin's
(/admin/settings/llm: the global roles and keys, users' keys listed and
revoked) and a user's own (/me/settings/llm: their role choices and keys).

No response carries an API key or its ciphertext (encrypted_api_key,
api_key_nonce; tests/unit/api/test_no_key_material.py): a key's status is
its last 4 characters and its version.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from core.dto.inference import ReasoningEffort
from core.models.response import Page

RoleProvider = Literal["local", "groq", "xai"]
KeyedProvider = Literal["groq", "xai"]
ProbeErrorCode = Literal[
    "LLM_CREDENTIAL_MISSING",
    "PROVIDER_AUTH_FAILED",
    "PROVIDER_RATE_LIMITED",
    "PROVIDER_TIMEOUT",
    "PROVIDER_UNREACHABLE",
    "PROVIDER_ERROR",
]


class LLMRoleResponse(BaseModel):
    provider: RoleProvider
    model: str
    temperature: float | None = Field(
        default=None, description="Replaces the caller's temperature; null: the caller's."
    )
    max_tokens: int | None = Field(
        default=None, description="Caps the caller's output tokens; null: no cap."
    )
    reasoning_effort: ReasoningEffort | None = Field(
        default=None,
        description="Sent only to a model that takes it; null: the provider's default.",
    )
    source: Literal["db", "env", "default"]
    locked: bool = Field(description="Pinned by RUNTIME_SETTINGS_LOCKED; can't be changed here.")
    version: int = Field(description="Send back on PUT (optimistic locking); 0: not stored.")
    updated_at: datetime | None = None


class LLMModelResponse(BaseModel):
    id: str
    reasoning: bool
    supports_reasoning_effort: bool


class LLMProviderModelsResponse(BaseModel):
    provider: RoleProvider
    configured: bool = Field(
        description="Has an API key (stored or env); local needs none. A role can only move "
        "to a configured provider."
    )
    models: list[LLMModelResponse] = Field(description="The models a role may name.")


class LLMSettingsResponse(BaseModel):
    routing: LLMRoleResponse
    query: LLMRoleResponse
    providers: list[LLMProviderModelsResponse]


class UpdateLLMRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: RoleProvider
    model: str = Field(min_length=1, max_length=128)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1)
    reasoning_effort: ReasoningEffort | None = None
    version: int = Field(ge=0, description="The version last read; 0 when not stored.")

    def value(self) -> dict[str, Any]:
        return self.model_dump(exclude={"version"})


class UpdateLLMSettingsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    routing: UpdateLLMRoleRequest | None = None
    query: UpdateLLMRoleRequest | None = None


class PublicKeyJwk(BaseModel):
    kty: Literal["RSA"]
    kid: str
    alg: Literal["RSA-OAEP-256"]
    use: Literal["enc"]
    key_ops: list[Literal["encrypt"]]
    n: str
    e: str


class CredentialKeyResponse(BaseModel):
    kid: str
    alg: Literal["RSA-OAEP-256"]
    public_key_jwk: PublicKeyJwk


class ProviderCredentialResponse(BaseModel):
    provider: KeyedProvider
    configured: bool
    source: Literal["db", "env", "none"] = Field(
        description="db: set here; env: the deployment's env var; none: no key."
    )
    fingerprint: str | None = Field(
        default=None, description="The stored key's last 4 characters (db only)."
    )
    updated_at: datetime | None = None
    version: int = Field(
        description="Send back on PUT/DELETE (optimistic locking); 0: no stored key."
    )


class SetProviderCredentialRequest(BaseModel):
    """
    The key, encrypted in the browser to the transport key (RSA-OAEP,
    SHA-256) as the JSON {"provider", "api_key", "iat"}.
    """

    model_config = ConfigDict(extra="forbid")

    kid: str = Field(min_length=1, max_length=32, description="The transport key id used.")
    ciphertext_b64: str = Field(min_length=1, max_length=4096)
    version: int = Field(ge=0, description="The version last read; 0 when no key is stored.")


class ProviderTestResponse(BaseModel):
    ok: bool
    latency_ms: int
    error_code: ProbeErrorCode | None = Field(
        default=None, description="Why the test failed; never the provider's own message."
    )


# -- users' own keys, as an admin sees them -------------------------------------


class UserProviderKeyItem(BaseModel):
    """A user's own key: whose, which provider, its last 4 characters."""

    user_id: str
    email: str | None = None
    provider: KeyedProvider
    api_key_fingerprint: str
    updated_at: datetime


class UserProviderKeyPage(Page[UserProviderKeyItem]):
    pass


class RevokedUserKeyResponse(BaseModel):
    user_id: str
    provider: KeyedProvider


# -- a user's own settings (/me/settings/llm) -----------------------------------


class LLMRoleChoice(BaseModel):
    provider: RoleProvider
    model: str
    temperature: float | None = None
    max_tokens: int | None = None
    reasoning_effort: ReasoningEffort | None = None


class UserLLMRoleResponse(BaseModel):
    effective: LLMRoleChoice = Field(description="What the user's turns run with.")
    source: Literal["user", "global", "env"] = Field(
        description="user: their own choice; global: an admin's; env: the deployment default."
    )
    fallback_reason: Literal["no_key", "model_not_allowed"] | None = Field(
        default=None,
        description="Why their own choice isn't used (the global role is): no API key for its "
        "provider is available to them, or its model can no longer be chosen.",
    )
    choice: LLMRoleChoice | None = Field(
        default=None, description="Their saved choice, shown even while not used."
    )
    version: int = Field(description="Send back on PUT/DELETE; 0: no saved choice.")
    updated_at: datetime | None = None


class UserLLMSettingsResponse(BaseModel):
    overrides_enabled: bool
    api_keys_enabled: bool
    routing: UserLLMRoleResponse
    query: UserLLMRoleResponse
    providers: list[LLMProviderModelsResponse] = Field(
        description="The models the user may choose; configured: a key is available to them."
    )


class UserProviderKeyResponse(BaseModel):
    provider: KeyedProvider
    has_own_key: bool
    global_available: bool = Field(
        description="A global or deployment key is used when they have none."
    )
    api_key_fingerprint: str | None = Field(
        default=None, description="Their key's last 4 characters."
    )
    updated_at: datetime | None = None
    version: int = Field(description="Send back on PUT/DELETE; 0: no key of their own.")
