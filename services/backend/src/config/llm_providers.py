"""
The LLM provider spec: llm_providers.yaml, loaded and checked.

Everything the app knows about a provider or a model comes from that file:
its adapter, URL, key env var, timeouts, API quirks, and each model's
capabilities, budget and price. Code names none of them
(tests/unit/test_no_provider_literals.py). How to add one:
docs/llm/ONBOARDING_PROVIDER.md.

Timeouts are per provider, taken from the provider a turn's role resolves
to (after the user's own choice and any fallback):
- ``planner_timeout_s``: the planner's call (PLANNER_TIMEOUT_S / the
  planner.timeout_s runtime setting, when set explicitly, replaces local's
  only; wiring/factories/planner.py);
- ``agent_budget_s``: an agent's execution time budget (the answer role);
  never more than ``turn_deadline_s``;
- ``check_timeout_s``: a model check, a key test and a model-list fetch;
- ``turn_deadline_s``: one chat turn, end to end. A turn's deadline is the
  longest of the providers it uses: the routing and answer roles', and
  local's when the internal calls (judges, prompt classifier) run locally.
  turn.deadline_s, when set explicitly, overrides every provider; the
  graph's 300 s timeout caps either. A hosted provider's is at most
  HOSTED_TURN_DEADLINE_CAP_S: work that needs longer belongs in a background
  job, not a chat turn.
Each HTTP call has its own transport timeouts, separate from these:
LLM_HTTP_*_TIMEOUT_S (config/llm.py), or the provider's ``http``.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import httpx
import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictStr,
    ValidationError,
    field_validator,
    model_validator,
)

from config.base import env_value
from config.model_catalog import ModelCapabilities
from core.llm_models import LATEST_MODEL, LOCAL_PROVIDER

# The longest turn a hosted provider may be given. A flow that needs more
# than this runs as a background job with status polling, not a chat turn.
HOSTED_TURN_DEADLINE_CAP_S = 180.0

SPEC_FILE = Path(__file__).with_name("llm_providers.yaml")
SPEC_FILE_ENV = "LLM_PROVIDERS_FILE"


# Never set by extra_headers: the client's own, and where a credential goes.
# Names are compared in lower case.
_RESERVED_HEADERS = frozenset(
    {"content-type", "content-length", "transfer-encoding", "host", "cookie", "authorization"}
)
_AUTH_HEADER = re.compile(r"(^|-)(authorization|(api|auth|access)-?(key|token))$")
_HEADER_NAME = re.compile(r"[A-Za-z0-9!#$%&'*+.^_`|~-]+")
_HEADER_VALUE = re.compile(r"[\x20-\x7e]*")


class LLMSpecError(ValueError):
    """The provider spec can't be used: startup stops with this message."""


def check_validate_url(label: str, validate_url: str | None, base_url: str) -> None:
    """
    A key check sends the key to validate_url: https, and the host the
    provider's calls go to. ValueError otherwise; the URL isn't repeated.
    """

    if validate_url is None:
        return
    try:
        url, base = httpx.URL(validate_url), httpx.URL(base_url)
    except httpx.InvalidURL:
        raise ValueError(f"{label}: validate_url or base_url is not a URL") from None
    if url.scheme != "https" or not url.host:
        raise ValueError(f"{label}: validate_url must be an https URL")
    if url.userinfo:
        raise ValueError(f"{label}: validate_url must not hold a user name or password")
    if url.host != base.host:
        raise ValueError(
            f"{label}: validate_url must be on base_url's host ({base.host}), not {url.host}"
        )


StructuredOutputMode = Literal["json_schema", "json_object"]


class ModelTokenBudget(BaseModel):
    """What one model may be sent."""

    model_config = ConfigDict(frozen=True)

    context_window: int = Field(gt=0)
    max_request_tokens: int = Field(gt=0)
    max_output_tokens: int = Field(gt=0)

    @property
    def input_budget(self) -> int:
        """Tokens available for the prompt: the tighter of the two caps."""

        return min(self.context_window, self.max_request_tokens)


class ModelSpec(ModelCapabilities):
    """One model of a provider: ModelCapabilities, its id and its budget."""

    id: str = Field(min_length=1, max_length=128)
    supports_structured_output: bool = True
    # Only its token budget is known: not in the capability catalog, so a
    # model check decides whether it can serve a role.
    budget_only: bool = False
    context_window: int = Field(gt=0)
    # Most prompt tokens one request may carry; default: the whole window.
    max_request_tokens: int | None = Field(default=None, gt=0)
    max_output_tokens: int = Field(gt=0)
    # Replaces the provider's structured_output for this model.
    structured_output: StructuredOutputMode | None = None

    @model_validator(mode="before")
    @classmethod
    def _efforts_imply_reasoning(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("reasoning_efforts"):
            return {"reasoning": True, "supports_reasoning_effort": True, **data}
        return data

    def capabilities(self) -> ModelCapabilities:
        return ModelCapabilities(**self.model_dump(include=set(ModelCapabilities.model_fields)))

    def budget(self) -> ModelTokenBudget:
        return ModelTokenBudget(
            context_window=self.context_window,
            max_request_tokens=self.max_request_tokens or self.context_window,
            max_output_tokens=self.max_output_tokens,
        )


class HTTPTimeoutSpec(BaseModel):
    """A provider's own transport timeouts; unset: LLM_HTTP_*_TIMEOUT_S."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    connect_s: float | None = Field(default=None, gt=0)
    read_s: float | None = Field(default=None, gt=0)
    stream_idle_s: float | None = Field(default=None, gt=0)


class ProviderSpec(BaseModel):
    """One provider, without its models."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str = Field(min_length=1)
    # A name registered with @register_adapter (adapters/clients/llm/registry.py).
    adapter: str = "openai_compatible"
    base_url: str
    # Env vars that, when set, replace base_url and default_model.
    base_url_env: str | None = None
    default_model_env: str | None = None
    default_model: str | None = None
    # False: called without a key (never missing one, never off).
    needs_key: bool = True
    # Whether its calls use up a user's daily and weekly token quota
    # (core/quota.py). False: a provider we host ourselves.
    counts_toward_quota: bool = True
    api_key_env: str | None = None
    # Whether an admin may store the provider's key from Settings -> Models.
    # False: the env var (or the deployment's secrets) only.
    key_entry: bool = True
    # The provider's page of model ids, linked from Settings -> Models.
    models_url: str
    # Only this spec's models are taken from the provider's model list (the
    # rest are never added, so never checked).
    catalog_only: bool = False
    # One line shown beside the provider when it is chosen.
    hint: str | None = None

    planner_timeout_s: float = Field(default=30.0, gt=0)
    agent_budget_s: float = Field(default=50.0, gt=0)
    check_timeout_s: float = Field(default=10.0, gt=0)
    turn_deadline_s: float = Field(default=90.0, ge=10, le=300)
    http: HTTPTimeoutSpec = HTTPTimeoutSpec()
    # Sent on every request to the provider. Never a secret: a key comes from
    # api_key_env or Settings, and headers that carry one are refused.
    extra_headers: dict[str, StrictStr] = Field(default_factory=dict)
    # What a key check GETs with the key, instead of listing the models.
    validate_url: str | None = None

    # json_schema: the provider enforces the schema. json_object: it only
    # promises JSON, so the schema is put in the prompt.
    structured_output: StructuredOutputMode = "json_schema"
    # False: stream() sends one non-streamed call and yields its answer whole.
    streaming: bool = True
    # Where a reasoning effort goes in the request body, as a dotted path.
    reasoning_effort_param: str = "reasoning_effort"
    # The adapter's own options, checked against its options model at startup;
    # options_env: option name -> an env var that replaces it.
    options: dict[str, Any] = Field(default_factory=dict)
    options_env: dict[str, str] = Field(default_factory=dict)

    @field_validator("extra_headers")
    @classmethod
    def _headers_are_safe(cls, headers: dict[str, str]) -> dict[str, str]:
        # Names only in the messages: a value put here by mistake may be a key.
        names = [name.lower() for name in headers]
        for name, value in headers.items():
            if not _HEADER_NAME.fullmatch(name):
                raise ValueError(f"{name!r} is not a header name")
            if name.lower() in _RESERVED_HEADERS or _AUTH_HEADER.search(name.lower()):
                raise ValueError(f"{name!r} can't be set here")
            if names.count(name.lower()) > 1:
                raise ValueError(f"{name!r} is set twice")
            if not _HEADER_VALUE.fullmatch(value):
                raise ValueError(f"{name!r} must be printable ASCII on one line")
        return headers

    @model_validator(mode="after")
    def _key_check_is_on_the_provider(self) -> ProviderSpec:
        if self.validate_url is not None and not self.needs_key:
            raise ValueError(f"{self.label}: validate_url needs a provider with a key")
        check_validate_url(self.label, self.validate_url, self.base_url)
        return self

    @model_validator(mode="after")
    def _budgets_fit_the_turn(self) -> ProviderSpec:
        # An agent budget longer than the turn never applies: the turn's
        # deadline always cuts in first (the 120 s hosted budget under a
        # 60 s turn before 2026-12-16).
        if self.agent_budget_s > self.turn_deadline_s:
            raise ValueError(
                f"{self.label}: agent_budget_s ({self.agent_budget_s:g}) must not exceed "
                f"turn_deadline_s ({self.turn_deadline_s:g})"
            )
        if self.needs_key and self.turn_deadline_s > HOSTED_TURN_DEADLINE_CAP_S:
            raise ValueError(
                f"{self.label}: turn_deadline_s ({self.turn_deadline_s:g}) must not exceed "
                f"{HOSTED_TURN_DEADLINE_CAP_S:g} for a hosted provider"
            )
        if self.needs_key and not self.key_entry and not self.api_key_env:
            raise ValueError(f"{self.label}: key_entry false needs api_key_env")
        return self

    @property
    def env_names(self) -> tuple[str, ...]:
        """Every env var the provider reads."""

        names = (self.api_key_env, self.base_url_env, self.default_model_env)
        return (*(name for name in names if name), *self.options_env.values())


class ProviderEntry(ProviderSpec):
    """A provider as the file lists it: its id, its spec and its models."""

    # At most 32 characters: the provider columns' width.
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")
    default_model: str = Field(min_length=1)
    models: tuple[ModelSpec, ...] = ()

    @model_validator(mode="after")
    def _models_are_consistent(self) -> ProviderEntry:
        ids = [model.id for model in self.models]
        repeated = sorted({model for model in ids if ids.count(model) > 1})
        if repeated:
            raise ValueError(f"{self.id}: models listed twice: {', '.join(repeated)}")
        if LATEST_MODEL in ids:
            raise ValueError(f"{self.id}: {LATEST_MODEL!r} is reserved, not a model id")
        if self.default_model not in ids:
            raise ValueError(f"{self.id}: default_model {self.default_model!r} is not in models")
        return self

    def model_structured_outputs(self) -> dict[str, StructuredOutputMode]:
        """The models with a structured_output of their own."""

        return {
            model.id: model.structured_output
            for model in self.models
            if model.structured_output is not None
        }

    def provider(self) -> ProviderSpec:
        return ProviderSpec(
            **{name: getattr(self, name) for name in ProviderSpec.model_fields},
        )


class InternalSpec(BaseModel):
    """The provider and models of the app's own calls (judges, summaries, ...)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: str
    judge_model: str
    summarization_model: str
    memory_extraction_model: str
    prompt_guard_model: str = ""


class DefaultsSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    planner_failover_provider: str = ""
    internal: InternalSpec


class LLMSpec(BaseModel):
    """The whole file."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    defaults: DefaultsSpec
    providers: tuple[ProviderEntry, ...]

    @model_validator(mode="after")
    def _references_exist(self) -> LLMSpec:
        ids = [entry.id for entry in self.providers]
        repeated = sorted({name for name in ids if ids.count(name) > 1})
        if repeated:
            raise ValueError(f"providers listed twice: {', '.join(repeated)}")
        entries = {entry.id: entry for entry in self.providers}
        local = entries.get(LOCAL_PROVIDER)
        if local is None or local.needs_key:
            raise ValueError(
                f"a keyless provider {LOCAL_PROVIDER!r} is required: every role falls back to it"
            )
        internal = self.defaults.internal
        keyed = [name for name, entry in entries.items() if entry.needs_key]
        for field, name in (
            ("planner_failover_provider", self.defaults.planner_failover_provider),
            ("internal.provider", internal.provider),
        ):
            if name not in keyed and not (field == "planner_failover_provider" and not name):
                raise ValueError(
                    f"defaults.{field}: {name!r} is not one of the providers with a key "
                    f"({', '.join(keyed)})"
                )
        known = {model.id for model in entries[internal.provider].models}
        # Not prompt_guard_model: a classifier, never in the chat catalog.
        for field in ("judge_model", "summarization_model", "memory_extraction_model"):
            if getattr(internal, field) not in known:
                raise ValueError(
                    f"defaults.internal.{field}: {getattr(internal, field)!r} is not a model "
                    f"of {internal.provider!r}"
                )
        return self

    def entry(self, provider: str) -> ProviderEntry:
        return next(entry for entry in self.providers if entry.id == provider)

    @property
    def provider_ids(self) -> tuple[str, ...]:
        return tuple(entry.id for entry in self.providers)

    @property
    def env_names(self) -> frozenset[str]:
        return frozenset(name for entry in self.providers for name in entry.env_names)


@lru_cache(maxsize=8)
def load_llm_spec(path: Path) -> LLMSpec:
    """The spec at ``path``. Raises LLMSpecError naming the file and what is wrong."""

    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return LLMSpec.model_validate(data)
    except (OSError, yaml.YAMLError) as exc:
        raise LLMSpecError(f"LLM provider spec {path}: {exc}") from exc
    except ValidationError as exc:
        problems = "; ".join(
            f"{_where(error['loc'], data)}: {error['msg'].removeprefix('Value error, ')}"
            for error in exc.errors(include_input=False, include_url=False)
        )
        raise LLMSpecError(f"LLM provider spec {path}: {problems}") from None


def _where(loc: tuple[int | str, ...], data: Any) -> str:
    """An error's place, list positions as the ids found there: providers.<id>.models.<id>."""

    parts: list[str] = []
    for part in loc:
        try:
            data = data[part]
        except (KeyError, IndexError, TypeError):
            data = None
        named = isinstance(part, int) and isinstance(data, dict) and data.get("id")
        parts.append(str(named or part))
    return ".".join(parts) or "file"


def llm_spec() -> LLMSpec:
    """The spec in use: LLM_PROVIDERS_FILE's, else llm_providers.yaml."""

    return load_llm_spec(Path(env_value(SPEC_FILE_ENV) or SPEC_FILE))


def default_llm_providers() -> dict[str, ProviderSpec]:
    return {entry.id: entry.provider() for entry in llm_spec().providers}


def with_spec_defaults(value: Any) -> Any:
    """
    LLM_PROVIDERS as given (env JSON), each provider's missing fields taken
    from the spec. It selects and tunes providers; it can't add one.
    """

    if not isinstance(value, dict):
        return value
    known = default_llm_providers()
    unknown = sorted(set(value) - set(known))
    if unknown:
        raise ValueError(
            f"LLM_PROVIDERS names unknown provider(s) {', '.join(unknown)}: "
            f"add them to {SPEC_FILE.name}"
        )
    return {
        name: {**known[name].model_dump(), **given} if isinstance(given, dict) else given
        for name, given in value.items()
    }
