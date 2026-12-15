"""
Runtime settings registry: every behaviour setting that can be changed
without a redeploy, through the system_settings table.

For each key: its type and validation, where its bootstrap value comes
from (an env-backed field of Settings, whose code default applies when
the env var isn't set), whether a change needs a restart, and its scope.
Unknown keys are rejected. Precedence: database value, then env var,
then code default; a key listed in RUNTIME_SETTINGS_LOCKED ignores the
database and can't be written.

Only wiring/runtime_settings.py (RuntimeSettingsService) and the admin
settings service read or write these; feature code reads the resulting
core.runtime_config.RuntimeConfig.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, NoReturn
from urllib.parse import urlparse

from config.model_catalog import capabilities_for
from core.constants import DEFAULT_USER_ROLE
from core.dto.inference import REASONING_EFFORTS
from core.exceptions.settings import SettingNotFoundError, SettingValidationError
from core.llm_roles import LLMRoleConfig
from core.quota import QuotaLimit
from core.runtime_config import RuntimeConfig

if TYPE_CHECKING:
    from config.settings import Settings

ValueType = Literal[
    "bool",
    "int",
    "float",
    "string",
    "url",
    "enum",
    "duration",
    "llm_role",
    "quota_limits",
    "quota_overrides",
    "model_allowlist",
]
Source = Literal["db", "env", "default"]

# Ollama keep_alive: a duration ("30m", "1h", "90s") or a number of seconds.
_DURATION = re.compile(r"^-?\d+(\.\d+)?(ms|s|m|h)?$")
# Largest JSON value a write may carry (bytes of its repr).
MAX_VALUE_CHARS = 2048
# Providers an LLM role (core/llm_roles.py) may name.
LLM_ROLE_PROVIDERS = ("local", "groq", "xai")
_LLM_ROLE_FIELDS = frozenset({"provider", "model", "temperature", "max_tokens", "reasoning_effort"})
_MAX_ROLE_TOKENS = 131_072
# quota.limits / quota.user_overrides: a window's limit is a whole number of
# tokens, or null for unlimited.
_QUOTA_FIELDS = ("daily_tokens", "weekly_tokens")
_MAX_QUOTA_TOKENS = 10**12
_MAX_QUOTA_KEY_CHARS = 64
QUOTA_LIMITS_KEY = "quota.limits"
LLM_USER_OVERRIDES_KEY = "llm.user_overrides_enabled"
LLM_USER_API_KEYS_KEY = "llm.user_api_keys_enabled"
LLM_USER_ALLOWED_MODELS_KEY = "llm.user_allowed_models"
QUOTA_OVERRIDES_KEY = "quota.user_overrides"
# quota.user_overrides grows with the users it names.
MAX_OVERRIDES_CHARS = 65_536


@dataclass(frozen=True, slots=True)
class SettingSpec:
    key: str
    value_type: ValueType
    description: str
    # The Settings section and field holding the env/code-default value.
    section: str
    field: str
    # The RuntimeConfig attribute this key sets.
    config_attr: str
    requires_restart: bool = False
    choices: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    nullable: bool = False
    is_secret: bool = False
    scope: Literal["global"] = "global"
    # Env vars behind a computed ``field`` (a property): any of them set
    # makes the bootstrap value's source "env".
    env_fields: tuple[str, ...] = ()
    # Largest value a write may carry (characters of its repr).
    max_chars: int = MAX_VALUE_CHARS

    def bootstrap(self, settings: Settings) -> tuple[Any, Source]:
        """The env value if the env var is set, else the code default."""

        section = getattr(settings, self.section)
        value = getattr(section, self.field)
        fields = self.env_fields or (self.field,)
        source: Source = (
            "env" if any(name in section.model_fields_set for name in fields) else "default"
        )
        return value, source

    def validate(self, value: Any) -> Any:
        """``value`` coerced to this key's type, or SettingValidationError."""

        if value is None:
            if self.nullable:
                return None
            return self._fail("must not be empty")
        if len(repr(value)) > self.max_chars:
            return self._fail(f"is longer than {self.max_chars} characters")
        if self.value_type == "llm_role":
            return self._validate_llm_role(value)
        if self.value_type == "quota_limits":
            return self._validate_quota_limits(value)
        if self.value_type == "quota_overrides":
            return self._validate_quota_overrides(value)
        if self.value_type == "model_allowlist":
            return self._validate_model_allowlist(value)

        if self.value_type == "bool":
            if not isinstance(value, bool):
                return self._fail("must be true or false")
            return value
        if self.value_type in ("int", "float"):
            if isinstance(value, bool) or not isinstance(value, int | float):
                return self._fail("must be a number")
            if self.value_type == "int" and not float(value).is_integer():
                return self._fail("must be a whole number")
            number = int(value) if self.value_type == "int" else float(value)
            if self.minimum is not None and number < self.minimum:
                return self._fail(f"must be at least {self.minimum:g}")
            if self.maximum is not None and number > self.maximum:
                return self._fail(f"must be at most {self.maximum:g}")
            return number
        if not isinstance(value, str) or not value.strip():
            return self._fail("must be a non-empty string")
        text = value.strip()
        if self.value_type == "enum" and text not in self.choices:
            return self._fail(f"must be one of {', '.join(self.choices)}")
        if self.value_type == "url":
            parsed = urlparse(text)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                return self._fail("must be an http(s) URL with a host")
        if self.value_type == "duration" and not _DURATION.match(text):
            return self._fail('must be a duration like "30m", "1h" or "90s"')
        return text

    def _validate_llm_role(self, value: Any) -> dict[str, Any]:
        """
        Shape only: {provider, model, temperature?, max_tokens?,
        reasoning_effort?}. Whether the model is in the catalog, and can
        serve a role, is a cross-key rule
        (validate_combination), since the catalog is configuration.
        """

        if not isinstance(value, dict):
            return self._fail("must be an object with provider and model")
        unknown = set(value) - _LLM_ROLE_FIELDS
        if unknown:
            return self._fail(f"has unknown field(s): {', '.join(sorted(unknown))}")
        provider = value.get("provider")
        if provider not in LLM_ROLE_PROVIDERS:
            return self._fail(f"provider must be one of {', '.join(LLM_ROLE_PROVIDERS)}")
        model = value.get("model")
        if not isinstance(model, str) or not model.strip() or len(model) > 128:
            return self._fail("model must be a non-empty model id")
        temperature = value.get("temperature")
        if temperature is not None and (
            isinstance(temperature, bool)
            or not isinstance(temperature, int | float)
            or not 0 <= temperature <= 2
        ):
            return self._fail("temperature must be a number from 0 to 2")
        max_tokens = value.get("max_tokens")
        if max_tokens is not None and (
            isinstance(max_tokens, bool)
            or not isinstance(max_tokens, int)
            or not 1 <= max_tokens <= _MAX_ROLE_TOKENS
        ):
            return self._fail(f"max_tokens must be a whole number from 1 to {_MAX_ROLE_TOKENS}")
        reasoning_effort = value.get("reasoning_effort")
        if reasoning_effort is not None and reasoning_effort not in REASONING_EFFORTS:
            return self._fail(f"reasoning_effort must be one of {', '.join(REASONING_EFFORTS)}")
        return LLMRoleConfig(
            provider=provider,
            model=model.strip(),
            temperature=None if temperature is None else float(temperature),
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
        ).to_value()

    def _validate_model_allowlist(self, value: Any) -> dict[str, list[str]]:
        """
        Shape only: {provider: [model, ...]}. Whether each model is in the
        catalog is a cross-key rule (validate_combination).
        """

        if not isinstance(value, dict):
            return self._fail("must be an object of providers to lists of models")
        allowed: dict[str, list[str]] = {}
        for provider, models in value.items():
            if provider not in LLM_ROLE_PROVIDERS:
                return self._fail(f"provider must be one of {', '.join(LLM_ROLE_PROVIDERS)}")
            if not isinstance(models, list) or not all(
                isinstance(model, str) and model.strip() for model in models
            ):
                return self._fail(f"[{provider}] must be a list of model ids")
            names = [model.strip() for model in models]
            if len(set(names)) != len(names):
                return self._fail(f"[{provider}] lists a model twice")
            allowed[provider] = names
        return allowed

    def _validate_quota_limits(self, value: Any) -> dict[str, dict[str, int | None]]:
        """{role: {daily_tokens, weekly_tokens}}; the default user role must be listed."""

        if not isinstance(value, dict):
            return self._fail("must be an object of role names to limits")
        limits = {
            self._quota_key(role, "role"): self._quota_limit(role, limit, partial=False)
            for role, limit in value.items()
        }
        if DEFAULT_USER_ROLE not in limits:
            return self._fail(
                f"must list the {DEFAULT_USER_ROLE!r} role, whose limits apply to "
                "any role not listed"
            )
        return limits

    def _validate_quota_overrides(self, value: Any) -> dict[str, dict[str, int | None]]:
        """{user_id: {daily_tokens?, weekly_tokens?}}: each window named replaces the role's."""

        if not isinstance(value, dict):
            return self._fail("must be an object of user ids to limits")
        return {
            self._quota_key(user_id, "user id"): self._quota_limit(user_id, limit, partial=True)
            for user_id, limit in value.items()
        }

    def _quota_key(self, key: Any, what: str) -> str:
        if not isinstance(key, str) or not key.strip() or len(key) > _MAX_QUOTA_KEY_CHARS:
            return self._fail(f"has an invalid {what}")
        return key.strip()

    def _quota_limit(self, name: str, limit: Any, *, partial: bool) -> dict[str, int | None]:
        if not isinstance(limit, dict):
            return self._fail(f"[{name}] must be an object with daily_tokens and weekly_tokens")
        unknown = set(limit) - set(_QUOTA_FIELDS)
        if unknown:
            return self._fail(f"[{name}] has unknown field(s): {', '.join(sorted(unknown))}")
        missing = [field for field in _QUOTA_FIELDS if field not in limit]
        if partial and len(missing) == len(_QUOTA_FIELDS):
            return self._fail(f"[{name}] must set daily_tokens or weekly_tokens")
        if not partial and missing:
            return self._fail(f"[{name}] must set {' and '.join(missing)} (null for unlimited)")
        result: dict[str, int | None] = {}
        for field_name in _QUOTA_FIELDS:
            if field_name not in limit:
                continue
            tokens = limit[field_name]
            if tokens is not None and (
                isinstance(tokens, bool)
                or not isinstance(tokens, int)
                or not 1 <= tokens <= _MAX_QUOTA_TOKENS
            ):
                return self._fail(f"[{name}] {field_name} must be a whole number of tokens or null")
            result[field_name] = tokens
        daily, weekly = result.get("daily_tokens"), result.get("weekly_tokens")
        if daily is not None and weekly is not None and weekly < daily:
            return self._fail(f"[{name}] weekly_tokens must be at least daily_tokens")
        return result

    def _fail(self, reason: str) -> NoReturn:
        raise SettingValidationError(key=self.key, message=f"{self.key} {reason}.")


REGISTRY: dict[str, SettingSpec] = {
    spec.key: spec
    for spec in (
        SettingSpec(
            key="rag.enabled",
            value_type="bool",
            description="Use retrieval over the indexed library (RAG). Off: answers are labeled general information.",
            section="features",
            field="RAG_ENABLED",
            config_attr="rag_enabled",
        ),
        SettingSpec(
            key="chat.provisional_stream",
            value_type="bool",
            description=(
                "Stream progress and the PII-redacted draft answer before the final checks; "
                "a correction event follows if the checks change it."
            ),
            section="features",
            field="CHAT_PROVISIONAL_STREAM",
            config_attr="chat_provisional_stream",
        ),
        SettingSpec(
            key="chat.turn_lifecycle",
            value_type="bool",
            description=(
                "Save each chat turn when it starts and mark how it ended (complete, "
                "failed or cancelled), so failed and abandoned turns stay in history."
            ),
            section="features",
            field="CHAT_TURN_LIFECYCLE_ENABLED",
            config_attr="chat_turn_lifecycle",
        ),
        SettingSpec(
            key="rag.preload",
            value_type="bool",
            description="Load the embedding and reranker models at startup when RAG is on.",
            section="features",
            field="RAG_PRELOAD",
            config_attr="",
            requires_restart=True,
        ),
        SettingSpec(
            key="rag.min_rerank_score",
            value_type="float",
            description="Cross-encoder probability below which a retrieved passage is dropped.",
            section="llm",
            field="rag_min_rerank_score",
            config_attr="rag_min_rerank_score",
            minimum=0.0,
            maximum=1.0,
        ),
        SettingSpec(
            key="rag.rerank_max_candidates",
            value_type="int",
            description="Most fused candidates the cross-encoder scores per search.",
            section="llm",
            field="rag_rerank_candidates",
            config_attr="rag_rerank_max_candidates",
            minimum=1,
            maximum=100,
        ),
        SettingSpec(
            key="routing.provider",
            value_type="enum",
            description="Planner LLM: default (local first, then the failover provider) or local only.",
            section="features",
            field="ROUTING_LLM_PROVIDER",
            config_attr="routing_provider",
            choices=("default", "local"),
        ),
        SettingSpec(
            key="routing.local_fallback_to_remote",
            value_type="bool",
            description="With local routing, fall back to the remote planner instead of failing.",
            section="features",
            field="LOCAL_ROUTING_FALLBACK_TO_REMOTE",
            config_attr="routing_local_fallback_to_remote",
        ),
        SettingSpec(
            key="llm.local.base_url",
            value_type="url",
            description="Ollama base URL.",
            section="llm",
            field="LLM_LOCAL_BASE_URL",
            config_attr="local_base_url",
            nullable=True,
        ),
        SettingSpec(
            key="llm.local.model",
            value_type="string",
            description="Ollama model name.",
            section="llm",
            field="LLM_LOCAL_MODEL",
            config_attr="local_model",
        ),
        SettingSpec(
            key="llm.local.timeout_s",
            value_type="float",
            description="Most seconds one Ollama request may take.",
            section="llm",
            field="LLM_LOCAL_TIMEOUT_S",
            config_attr="local_timeout_s",
            minimum=1,
            maximum=600,
        ),
        SettingSpec(
            key="llm.local.num_ctx",
            value_type="int",
            description="Context window Ollama loads the model with (also used by the warm-up).",
            section="llm",
            field="LLM_LOCAL_NUM_CTX",
            config_attr="local_num_ctx",
            minimum=2048,
            maximum=131072,
        ),
        SettingSpec(
            key="llm.local.keep_alive",
            value_type="duration",
            description="How long Ollama keeps the model loaded after a call.",
            section="llm",
            field="LLM_LOCAL_KEEP_ALIVE",
            config_attr="local_keep_alive",
        ),
        SettingSpec(
            key="llm.local.think",
            value_type="bool",
            description="Qwen3 thinking mode for the local model.",
            section="llm",
            field="LLM_LOCAL_THINK",
            config_attr="local_think",
        ),
        SettingSpec(
            key="llm.routing",
            value_type="llm_role",
            description=(
                "The planner's primary model: provider, model, and optional temperature and "
                "max tokens. routing.provider then decides only failover."
            ),
            section="llm",
            field="llm_routing_role",
            config_attr="llm_routing",
            env_fields=("LLM_ROUTING_PROVIDER", "LLM_ROUTING_MODEL"),
        ),
        SettingSpec(
            key="llm.query",
            value_type="llm_role",
            description=(
                "The agents' answer model: provider, model, and optional temperature and max tokens."
            ),
            section="llm",
            field="llm_query_role",
            config_attr="llm_query",
            env_fields=("LLM_QUERY_PROVIDER", "LLM_QUERY_MODEL"),
        ),
        SettingSpec(
            key=LLM_USER_OVERRIDES_KEY,
            value_type="bool",
            description=(
                "Whether users may pick their own models for the routing and query roles. "
                "Off: their choices are kept but ignored."
            ),
            section="llm",
            field="LLM_USER_OVERRIDES_ENABLED",
            config_attr="llm_user_overrides_enabled",
        ),
        SettingSpec(
            key=LLM_USER_API_KEYS_KEY,
            value_type="bool",
            description=(
                "Whether users may bring their own provider API keys (their calls then don't "
                "count toward their quota). Off: their keys are kept but ignored."
            ),
            section="llm",
            field="LLM_USER_API_KEYS_ENABLED",
            config_attr="llm_user_api_keys_enabled",
        ),
        SettingSpec(
            key=LLM_USER_ALLOWED_MODELS_KEY,
            value_type="model_allowlist",
            description=(
                "The catalog models users may pick: {provider: [model, ...]}; null for all. "
                "Routing still needs a model with structured output."
            ),
            section="llm",
            field="LLM_USER_ALLOWED_MODELS",
            config_attr="llm_user_allowed_models",
            nullable=True,
            max_chars=8192,
        ),
        SettingSpec(
            key=QUOTA_LIMITS_KEY,
            value_type="quota_limits",
            description=(
                "Token limits per user role: {role: {daily_tokens, weekly_tokens}}, null for "
                "unlimited. A role not listed gets the member role's."
            ),
            section="rate_limit",
            field="quota_role_limits",
            config_attr="quota_limits",
            env_fields=("TOKEN_QUOTA_DAILY", "TOKEN_QUOTA_WEEKLY"),
        ),
        SettingSpec(
            key=QUOTA_OVERRIDES_KEY,
            value_type="quota_overrides",
            description=(
                "Token limits for single users: {user_id: {daily_tokens?, weekly_tokens?}}; "
                "each window named replaces the role's limit."
            ),
            section="rate_limit",
            field="quota_user_overrides",
            config_attr="quota_user_overrides",
            max_chars=MAX_OVERRIDES_CHARS,
        ),
        SettingSpec(
            key="planner.timeout_s",
            value_type="float",
            description="Most seconds the planner's local-model call may take.",
            section="llm",
            field="PLANNER_TIMEOUT_S",
            config_attr="planner_timeout_s",
            minimum=1,
            maximum=300,
        ),
        SettingSpec(
            key="turn.deadline_s",
            value_type="float",
            description="Most seconds one chat turn may take, planning through guardrails.",
            section="agent_policy",
            field="TURN_DEADLINE_S",
            config_attr="turn_deadline_s",
            minimum=10,
            maximum=300,
        ),
        SettingSpec(
            key="turn.answer_reserve_s",
            value_type="float",
            description="Seconds of the turn planning leaves for the failover plan and the answer.",
            section="agent_policy",
            field="TURN_ANSWER_RESERVE_S",
            config_attr="turn_answer_reserve_s",
            minimum=0,
            maximum=120,
        ),
    )
}


def spec_for(key: str) -> SettingSpec:
    spec = REGISTRY.get(key)
    if spec is None:
        raise SettingNotFoundError(key=key)
    return spec


@dataclass(frozen=True, slots=True)
class EffectiveSetting:
    spec: SettingSpec
    value: Any
    source: Source
    locked: bool
    version: int = 0
    updated_by: str | None = None
    updated_at: Any = None
    bootstrap_value: Any = field(default=None, compare=False)


def resolve(
    *,
    settings: Settings,
    db_values: Mapping[str, Any],
    locked: frozenset[str],
) -> dict[str, EffectiveSetting]:
    """
    Effective value and source per key: the database value unless the key
    is locked or the stored value no longer validates (then env/default).
    """

    resolved: dict[str, EffectiveSetting] = {}
    for key, spec in REGISTRY.items():
        bootstrap_value, source = spec.bootstrap(settings)
        value = bootstrap_value
        if key in db_values and key not in locked:
            try:
                value = spec.validate(db_values[key])
                source = "db"
            except SettingValidationError:
                value = bootstrap_value
        resolved[key] = EffectiveSetting(
            spec=spec,
            value=value,
            source=source,
            locked=key in locked,
            bootstrap_value=bootstrap_value,
        )
    return resolved


def validate_combination(values: Mapping[str, Any], *, settings: Settings) -> None:
    """
    Cross-key rules on a full set of effective values. Raises
    SettingValidationError naming the key that breaks the rule.
    """

    if values["routing.local_fallback_to_remote"] and values["routing.provider"] != "local":
        raise SettingValidationError(
            key="routing.local_fallback_to_remote",
            message="routing.local_fallback_to_remote is only valid with routing.provider=local.",
        )
    if values["routing.local_fallback_to_remote"] and not settings.llm.PLANNER_FAILOVER_PROVIDER:
        raise SettingValidationError(
            key="routing.local_fallback_to_remote",
            message="routing.local_fallback_to_remote needs PLANNER_FAILOVER_PROVIDER to be set.",
        )
    if values["routing.provider"] == "local" and not values["llm.local.base_url"]:
        raise SettingValidationError(
            key="routing.provider",
            message="routing.provider=local needs llm.local.base_url.",
        )
    if values["routing.provider"] == "local" and not values["llm.local.model"]:
        raise SettingValidationError(
            key="routing.provider",
            message="routing.provider=local needs llm.local.model.",
        )
    # A role on the local provider without llm.local.base_url is allowed,
    # as the planner's local-first default always was: its calls fail and
    # fail over. Requiring it would refuse every admin write on a
    # deployment without Ollama.
    for role_key in ("llm.routing", "llm.query"):
        role = values[role_key]
        capabilities = capabilities_for(
            settings.llm.LLM_MODEL_CATALOG, role["provider"], role["model"]
        )
        if capabilities is None:
            raise SettingValidationError(
                key=role_key,
                message=(
                    f"{role_key}: {role['model']!r} is not in "
                    f"LLM_MODEL_CATALOG[{role['provider']!r}]."
                ),
            )
        if not capabilities.supports_structured_output:
            # The planner and the agents only call generate_structured()
            # (ExecutionPlanResponseSchema, AgentDecision).
            raise SettingValidationError(
                key=role_key,
                message=(
                    f"{role_key}: {role['model']!r} doesn't support structured output "
                    "(json_schema), which the planner and the agents need."
                ),
            )
    allowed = values[LLM_USER_ALLOWED_MODELS_KEY]
    for provider, models in (allowed or {}).items():
        unknown = [
            m
            for m in models
            if capabilities_for(settings.llm.LLM_MODEL_CATALOG, provider, m) is None
        ]
        if unknown:
            raise SettingValidationError(
                key=LLM_USER_ALLOWED_MODELS_KEY,
                message=(
                    f"{LLM_USER_ALLOWED_MODELS_KEY}: {', '.join(map(repr, unknown))} not in "
                    f"LLM_MODEL_CATALOG[{provider!r}]."
                ),
            )
    if values["routing.provider"] == "local" and values["llm.routing"]["provider"] != "local":
        raise SettingValidationError(
            key="routing.provider",
            message="routing.provider=local (local-only planning) needs llm.routing on provider local.",
        )
    if values["turn.answer_reserve_s"] >= values["turn.deadline_s"]:
        raise SettingValidationError(
            key="turn.answer_reserve_s",
            message="turn.answer_reserve_s must be less than turn.deadline_s.",
        )
    if not values["rag.enabled"] and not settings.llm.ALLOW_GENERAL_KNOWLEDGE:
        raise SettingValidationError(
            key="rag.enabled",
            message="rag.enabled=false needs ALLOW_GENERAL_KNOWLEDGE=true.",
        )


def to_runtime_config(values: Mapping[str, Any]) -> RuntimeConfig:
    """The RuntimeConfig for a full set of effective values."""

    kwargs: dict[str, Any] = {
        spec.config_attr: _config_value(spec, values[key])
        for key, spec in REGISTRY.items()
        if spec.config_attr
    }
    return RuntimeConfig(**kwargs)


def _config_value(spec: SettingSpec, value: Any) -> Any:
    if spec.value_type == "llm_role":
        return LLMRoleConfig.from_value(value)
    if spec.value_type == "quota_limits":
        return {role: QuotaLimit.from_value(limit) for role, limit in value.items()}
    if spec.value_type == "model_allowlist":
        return None if value is None else {p: tuple(models) for p, models in value.items()}
    return value


def mask(spec: SettingSpec, value: Any) -> Any:
    """What the API, logs and audit table may show of a value."""

    return "********" if spec.is_secret and value is not None else value


SnapshotProvider = Callable[[], RuntimeConfig]
