"""
Request/response models for the LLM settings APIs: the providers, their
shared keys and models, and the global role defaults (/settings/llm), and a
user's own role picks (/me/settings/llm).

No response carries an API key or its ciphertext (encrypted_api_key,
api_key_nonce; tests/unit/api/test_no_key_material.py): a key's status is
its last 4 characters.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

# A provider id of the server's provider list, which decides what exists:
# not an enum, so clients take the ids and labels from these responses.
RoleProvider = Annotated[str, Field(max_length=32, description="A provider id.")]
RoleName = Literal["routing", "query"]
ModelCheckErrorCode = Literal[
    "model_not_found",
    "structured_output_unsupported",
    "auth_failed",
    "rate_limited",
    "timeout",
    "provider_error",
]
ReasoningEffortValue = Literal["low", "medium", "high", "xhigh", "max"]
ModelStatus = Literal["needs_check", "ready", "failed", "retired"]
FallbackReason = Literal[
    "no_key", "key_invalid", "model_retired", "model_not_ready", "no_ready_model", "model_disabled"
]


class ProviderModelResponse(BaseModel):
    id: str
    model: str = Field(description="The provider's model id.")
    label: str = Field(description="Its name to show (the model id when it has no other).")
    roles: list[RoleName] = Field(description="The roles it may be the default of.")
    status: ModelStatus = Field(
        description="needs_check (being checked), ready (pickable), failed (see status_detail), "
        "retired (the provider no longer lists it)."
    )
    status_detail: ModelCheckErrorCode | None = None
    checked_at: datetime | None = None
    provider_created_at: datetime | None = Field(
        default=None, description="The provider's release date for it; null for local."
    )
    is_latest: bool = Field(description='The provider\'s newest ready model ("latest").')


class UnavailableModelResponse(BaseModel):
    id: str = Field(description="For POST /settings/llm/models/{model_id}/check.")
    model: str
    status: Literal["needs_check", "failed"]
    status_detail: ModelCheckErrorCode | None = None


class LLMProviderResponse(BaseModel):
    provider: RoleProvider
    label: str
    needs_key: bool
    models_url: str = Field(description="Where the provider lists its model ids.")
    hint: str | None = Field(default=None, description="One line to show beside it.")
    supports_latest: bool = Field(description='Whether "latest" can be a default\'s model.')
    key_env: str | None = Field(
        default=None, description="The server env var that can hold its key; null: none."
    )
    key_status: Literal["none", "ready", "invalid"] | None = Field(
        default=None,
        description="The shared key (null for a provider that takes none): none, ready "
        "(stored, or the env var), or invalid (stored but can't be opened: re-enter it).",
    )
    api_key_fingerprint: str | None = Field(
        default=None, description="The stored key's last 4 characters."
    )
    from_env: bool = Field(default=False, description="Backed by the server's env var.")
    key_entry: bool = Field(
        default=True,
        description="Whether a key can be stored here; false: the server's env var only "
        "(PUT /keys/{provider} answers 422 LLM_KEY_ENTRY_DISABLED).",
    )
    updated_at: datetime | None = None
    last_synced_at: datetime | None = Field(
        default=None, description="When its model list was last fetched (or tried)."
    )
    last_sync_error: ModelCheckErrorCode | None = Field(
        default=None, description="Why the last fetch failed (the models were left as they were)."
    )
    ready_count: int = Field(description="How many of its models are ready (pickable).")
    unavailable: list[UnavailableModelResponse] = Field(
        description="Its models that are not ready yet (being checked) or failed their check; "
        "retired ones are left out."
    )
    models: list[ProviderModelResponse]


class EffectiveModelResponse(BaseModel):
    provider: RoleProvider
    model: str
    model_id: str | None = Field(
        default=None, description="The global model's id (null: not in the model list)."
    )
    reasoning_effort: ReasoningEffortValue | None = Field(
        default=None,
        description="The reasoning effort it runs at (the role's, the user's pick's, or the "
        "model's default); null: none is sent (the provider's own default).",
    )


class LLMDefaultResponse(BaseModel):
    provider: RoleProvider
    model: str = Field(description='A model id, or "latest" (the provider\'s newest ready model).')
    source: Literal["db", "env", "default"]
    locked: bool = Field(description="Pinned by RUNTIME_SETTINGS_LOCKED; can't be changed here.")
    version: int = Field(description="0: not stored.")
    updated_at: datetime | None = None
    effective: EffectiveModelResponse = Field(description="What it resolves to now.")
    fallback_reason: FallbackReason | None = Field(
        default=None, description="Why it falls back to the local model now: computed on read."
    )


class LLMDefaultsResponse(BaseModel):
    routing: LLMDefaultResponse
    query: LLMDefaultResponse


class SetLLMDefaultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: RoleProvider
    model: str = Field(
        min_length=1,
        max_length=128,
        description='A ready model id, or "latest" (not for local).',
    )


class PublicKeyJwk(BaseModel):
    kty: Literal["EC"]
    crv: Literal["P-256"]
    x: str
    y: str
    kid: str
    alg: Literal["ECDH-ES+A256GCM"]
    use: Literal["enc"]


class KeyEncryptionResponse(BaseModel):
    kid: str = Field(description="sha256 of the public key, first 16 hex characters.")
    alg: Literal["ECDH-ES+A256GCM"]
    public_key_jwk: PublicKeyJwk


class EphemeralKeyJwk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kty: Literal["EC"]
    crv: Literal["P-256"]
    x: str = Field(max_length=64)
    y: str = Field(max_length=64)


class SetProviderKeyRequest(BaseModel):
    """The key, ECIES-encrypted in the browser: never the key itself."""

    model_config = ConfigDict(extra="forbid")

    kid: str = Field(max_length=64)
    epk_jwk: EphemeralKeyJwk
    iv: str = Field(max_length=32, description="base64url, 12 bytes.")
    ciphertext: str = Field(
        max_length=2048,
        description='base64url of AES-GCM({"provider", "api_key", "iat"}), associated data the kid.',
    )


class ProviderKeyTestResponse(BaseModel):
    ok: bool
    latency_ms: int
    error_code: ModelCheckErrorCode | None = None


class UserLLMRoleResponse(BaseModel):
    effective: EffectiveModelResponse = Field(description="The model this role runs with now.")
    source: Literal["user", "global", "fallback"] = Field(
        description="user: your pick; global: the default; fallback: the local default model."
    )
    picked: EffectiveModelResponse | None = Field(
        default=None,
        description="Your pick, in use or not (see fallback_reason); null: none (follow the "
        "default), and always null while user picks are off. Its reasoning_effort is the one "
        "you picked (null: Auto, the model's default).",
    )
    fallback_reason: FallbackReason | None = Field(
        default=None,
        description="Why your pick (or else the default) isn't used: computed on read.",
    )
    default: EffectiveModelResponse = Field(description="What the global default resolves to.")
    default_is_latest: bool = Field(description='The global default is set to "latest".')


class UserLLMProviderResponse(BaseModel):
    provider: RoleProvider
    label: str
    usable: bool = Field(description="Local, or its shared key works: its models can be picked.")
    unavailable_reason: Literal["no_key", "key_invalid"] | None = Field(
        default=None,
        description="Why it isn't usable: no_key (no API key configured) or key_invalid.",
    )
    key_entry: bool = Field(
        default=True,
        description="Whether its key is entered in Settings (false: set on the server only).",
    )
    key_env: str | None = Field(
        default=None, description="The server env var that can hold its key; null: none."
    )
    hint: str | None = Field(default=None, description="One line to show beside it.")
    supports_latest: bool = Field(description='Whether "latest" can be a default\'s model.')


class UserLLMModelResponse(BaseModel):
    id: str
    model: str
    label: str = Field(description="Its name to show (the model id when it has no other).")
    roles: list[RoleName] = Field(description="The roles you can pick it for.")
    supports_structured_output: bool = Field(description="Answers in a given JSON schema.")
    reasoning: bool | None = Field(
        default=None, description="Reasons before answering; null: unknown."
    )
    is_latest: bool = Field(description='The provider\'s newest ready model ("latest").')
    selectable: bool = Field(
        default=True,
        description="False: listed but not pickable now (an expensive model your "
        "administrator hasn't enabled); PUT answers 422 LLM_MODEL_NOT_SELECTABLE.",
    )
    context_window: int | None = Field(default=None, description="Tokens; null: unknown.")
    max_output_tokens: int | None = Field(
        default=None, description="Most tokens one answer may take; null: unknown."
    )
    input_price_per_mtok: float | None = Field(
        default=None, description="USD per million input tokens (base rate); null: not shown."
    )
    output_price_per_mtok: float | None = Field(
        default=None, description="USD per million output tokens (base rate); null: not shown."
    )
    reasoning_efforts: list[ReasoningEffortValue] = Field(
        default_factory=list,
        description="The reasoning efforts you can pick for it; empty: none (no selector).",
    )
    default_reasoning_effort: ReasoningEffortValue | None = Field(
        default=None, description='What "Auto" runs at; null: the provider\'s default.'
    )


class UserLLMSettingsResponse(BaseModel):
    overrides_enabled: bool = Field(
        description="Users may pick their own models. While false the defaults apply to "
        "everyone: picked is null, models_by_provider is empty and a pick is refused (403)."
    )
    planning: UserLLMRoleResponse
    answer: UserLLMRoleResponse
    providers: list[UserLLMProviderResponse]
    models_by_provider: dict[RoleProvider, list[UserLLMModelResponse]] = Field(
        description="Per provider, the models you can pick (ready, and its key works), newest "
        "first. Every provider is present (an empty list: none it can pick)."
    )


class SetUserLLMRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_id: str | None = Field(description="A ready model; null: follow the global default.")
    reasoning_effort: ReasoningEffortValue | None = Field(
        default=None,
        description="One of the model's reasoning_efforts; null: Auto (the model's default). "
        "Ignored when model_id is null.",
    )
