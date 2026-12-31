from __future__ import annotations

import os
from typing import Any, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

from config.base import BaseAppSettings
from config.llm_providers import (
    ProviderSpec,
    default_llm_providers,
    llm_spec,
    with_spec_defaults,
)
from config.model_catalog import ModelCapabilities, default_model_catalog
from core.dto.inference import ReasoningEffort
from core.llm_models import LOCAL_PROVIDER
from core.runtime_config import set_default_local_model


def _local_model() -> str:
    return llm_spec().entry(LOCAL_PROVIDER).default_model


class _ProviderEnv(PydanticBaseSettingsSource):
    """The env vars the provider spec names, which aren't fields here."""

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        return None, field_name, False  # unused: __call__ is overridden

    def __call__(self) -> dict[str, Any]:
        return {name: os.environ[name] for name in llm_spec().env_names if name in os.environ}


class LLMSettings(BaseAppSettings):
    """AI Providers, Local Models, Search Engines, and Observability."""

    # A validation error must never print the input: it holds provider keys.
    model_config = SettingsConfigDict(hide_input_in_errors=True)

    # Local LLM (Ollama). The planner always tries it first (wiring/
    # factories/planner.py). LLM_LOCAL decides whether agents may fall back to it
    # when their provider is unavailable (adapters/clients/llm/failover.py):
    # "ollama" (or "local") enables that; "none", the default, keeps agents
    # on that provider only, so a deployment without Ollama never tries it.
    LLM_LOCAL: Literal["ollama", "local", "none"] = "none"
    # Don't fail an agent call over to the local model when less than this
    # remains of its deadline (the agent turn's time budget or the graph
    # timeout); a fallback call still running at the deadline is cancelled.
    # 60 s assumes a GPU host. On a CPU-only host a realistic decision took
    # ~450 s (review R2), longer than the whole 300 s graph timeout.
    LLM_LOCAL_FAILOVER_MIN_SECONDS: float = Field(default=60.0, gt=0)
    LLM_LOCAL_BASE_URL: str | None = None
    # Most seconds the planner's local-model call may take (review R18);
    # a call still running is cancelled, then the plan is asked of
    # PLANNER_FAILOVER_PROVIDER within what is left of the request's
    # deadline (the 300 s graph timeout, started before planning), or the
    # request fails with 504 PLANNING_TIMEOUT. 45 s covers qwen3:8b warm on
    # a CPU host, measured with scripts/python/bench_planner.py on 2026-09-30
    # (~20 s per plan, p95 38 s); a cold model load (~80 s) is what the
    # startup warm-up and LLM_LOCAL_KEEP_ALIVE avoid.
    # Unset (the default): each provider's own planner_timeout_s
    # (LLM_PROVIDERS, config/llm_providers.py), taken from the provider the
    # turn's routing role resolves to: 30 s hosted, 120 s for local
    # (qwen3:8b on CPU planned in 28-56 s, 2026-12-15). Set explicitly (env,
    # or the planner.timeout_s runtime setting), it replaces local's only;
    # hosted providers keep their own, and startup logs a WARNING naming
    # both (wiring/factories/planner.py).
    PLANNER_TIMEOUT_S: float | None = Field(default=None, gt=0)
    # How long to wait for the local model's TCP connection before the
    # call fails (so the planner fails over at once when Ollama is down).
    # Independent of PLANNER_TIMEOUT_S, which bounds the generate call.
    LLM_LOCAL_CONNECT_TIMEOUT_S: float = Field(default=3.0, gt=0)
    # After this many consecutive local planner failures (timeout or
    # error), the planner skips the local model and asks the failover
    # provider directly until PLANNER_CIRCUIT_OPEN_S has passed; the
    # next plan then tries the local model again. Counted per routing mode
    # (routing.provider default vs local): local-only failures never send
    # default-mode plans to the failover provider.
    PLANNER_CIRCUIT_FAILURES: int = Field(default=2, gt=0)
    # The planner's view of the conversation (agentic/planning/prompts/
    # planning.py): the last PLANNER_HISTORY_MAX_MESSAGES messages, each
    # assistant message cut to PLANNER_HISTORY_ASSISTANT_CHARS. It routes;
    # the agents still get the whole history. Measured 2026-12-07: 8-13 s
    # off a local plan with two earlier turns, same routing accuracy
    # (docs/debug/local-planner-speed.md).
    PLANNER_HISTORY_MAX_MESSAGES: int = Field(default=4, ge=0)
    PLANNER_HISTORY_ASSISTANT_CHARS: int = Field(default=300, gt=0)
    PLANNER_CIRCUIT_OPEN_S: float = Field(default=300.0, gt=0)
    # Provider the planner fails over to when the local model times out or
    # errors: one that takes a key (default: the spec's), or "" for no failover (a local timeout
    # is then 504 PLANNING_TIMEOUT, a local error 503 PLANNING_UNAVAILABLE).
    PLANNER_FAILOVER_PROVIDER: str = Field(
        default_factory=lambda: llm_spec().defaults.planner_failover_provider
    )
    # Retry-After (seconds) sent with 503 PLANNING_UNAVAILABLE: the local
    # model (and the failover provider, if set) failed with an error, not
    # a timeout (a timeout is still 504 PLANNING_TIMEOUT).
    PLANNER_UNAVAILABLE_RETRY_AFTER_S: int = Field(default=30, gt=0)
    # How long Ollama keeps the model loaded after a call (Ollama's
    # keep_alive; its own default is 5m). Sent on every local call and by
    # the startup warm-up, so the planner rarely meets a cold load.
    LLM_LOCAL_KEEP_ALIVE: str = "30m"
    # Most seconds one Ollama request may take end to end (the caller's
    # own limits, e.g. PLANNER_TIMEOUT_S, usually cut it sooner).
    LLM_LOCAL_TIMEOUT_S: float = Field(default=300.0, gt=0)
    # Context window Ollama loads the model with (num_ctx). The warm-up and
    # every call send the same value, so the first call doesn't reload.
    LLM_LOCAL_NUM_CTX: int = Field(default=32_768, ge=2_048)
    # Qwen3 thinking mode; off (any <think> block is stripped anyway).
    LLM_LOCAL_THINK: bool = False
    LLM_LOCAL_MODEL: str = Field(default_factory=_local_model)

    # Provider-independent inference defaults
    LLM_TEMPERATURE: float = 0.2
    LLM_TOP_P: float | None = None
    LLM_MAX_OUTPUT_TOKENS: int | None = None

    # Search & RAG
    SEARXNG_BASE_URL: str
    mcp_rag_server_url: str = "http://searxng:8080"
    # Messaging MCP servers behind the email/email_send and slack/
    # slack_post tools. Unset (the default) registers no server: the
    # tools stay registered, but every call to them fails cleanly with
    # "unknown MCP server". No agent is granted them unless
    # ENABLE_MESSAGING_TOOLS is on (config/agent_policy.py).
    MCP_GMAIL_SERVER_URL: str | None = None
    MCP_SLACK_SERVER_URL: str | None = None
    web_research_max_concurrency: int = 10
    web_research_fetch_timeout_seconds: int = 10
    web_research_max_chars_per_page: int = 2000
    # Cross-encoder relevance probability (0-1) below which a retrieved
    # chunk is not returned as evidence. 0.0 (off) because every floor
    # measured regresses the retrieval gate on golden set v2 (2026-12-04,
    # cap 8, full chunks): 0.05 -> 81.67% pass / MRR 0.644, 0.3 -> 70.00% /
    # 0.567, against 90.00% / 0.662 with none. bge-reranker-base is not
    # calibrated on this corpus (7 of 60 answerable queries score < 0.3),
    # and it scores "article 21" at 0.996 against the Handlooms Act's
    # "articles", so a floor can't detect that miss either; the evidence
    # coverage judge does (agentic/evaluation/evidence_coverage.py).
    rag_min_rerank_score: float = 0.0
    # Cross-encoder candidates after RRF, and characters of each chunk
    # sent to it. Golden set v2 (2026-12-04): 20 full chunks (before)
    # 90.00% / MRR 0.671, search p50 12.6 s under load; 8 x 400 chars
    # 90.00% / MRR 0.647, p50 1.8 s. Isolated predict(): 20 full chunks
    # 10.5 s, 8 x 400 chars 1.2 s (CPU, 4 torch threads).
    rag_rerank_candidates: int = 8
    rag_rerank_passage_chars: int = 400
    # Consecutive retrieval/search steps that find nothing above
    # rag_min_rerank_score before the agent stops searching and answers.
    NO_EVIDENCE_TOOL_STEPS: int = Field(default=2, gt=0)
    # When the library has no matching chunk, answer from general
    # knowledge with an explicit label instead of saying only that the
    # library doesn't contain it. The answer still goes through the
    # evaluator. False selects the library-only reply.
    ALLOW_GENERAL_KNOWLEDGE: bool = True
    # Per-search timeout (capped by the request deadline) and a breaker
    # that skips SearXNG for SEARXNG_CIRCUIT_OPEN_S after this many
    # consecutive failures (errors, timeouts, all engines unresponsive).
    SEARXNG_TIMEOUT_S: float = Field(default=4.0, gt=0)
    SEARXNG_CIRCUIT_FAILURES: int = Field(default=3, gt=0)
    SEARXNG_CIRCUIT_OPEN_S: float = Field(default=60.0, gt=0)
    # JSON overlay of config.model_budget.default_model_budgets.
    LLM_MODEL_BUDGETS: str = ""
    # RRF (Reciprocal Rank Fusion) smoothing constant for hybrid
    # retrieval merge — distinct from rag_min_rerank_score above.
    rag_rrf_k: int = 60
    rag_chunk_size: int = 800
    rag_chunk_overlap: int = 100
    # Single switch point between the two FaithfulnessBackend
    # implementations (see agentic/evaluation/judging/faithfulness_backend.py) --
    # "legacy" is the proven hand-rolled judge (RAGEvaluator.faithfulness()),
    # "ragas" is the ragas-library-backed one. Default stays "legacy"
    # until "ragas" is validated; both FaithfulnessMetric and
    # OnlineEvalSampler get their backend from the same factory
    # (wiring/factories/evaluation.py's build_faithfulness_backend), so
    # flipping this one value changes both at once.
    faithfulness_backend: Literal["legacy", "ragas"] = "legacy"

    # What the provider spec's env vars hold (keys, URLs, default models,
    # adapter options), by env var name; filled from the environment, never
    # set by hand. Read through provider_env() and the helpers below.
    LLM_PROVIDER_ENV: dict[str, SecretStr] = Field(default_factory=dict)

    # The internal calls' models, on the spec's internal provider
    # (llm_providers.yaml defaults.internal, which gives the defaults and
    # why). Each must be one of that provider's models in the spec.
    # Judge calls only (faithfulness/relevancy/precision/recall, harmful
    # content; wiring/factories/evaluation.py::build_llm_judge()).
    JUDGE_MODEL: str = Field(default_factory=lambda: llm_spec().defaults.internal.judge_model)
    # Conversation summarization only (application/services/
    # conversation_summarization.py, which logs each call's model and tokens).
    SUMMARIZATION_MODEL: str = Field(
        default_factory=lambda: llm_spec().defaults.internal.summarization_model
    )
    # Most seconds the conversation-summarization call may take (review
    # G1), and never more than is left of the request's deadline, which
    # ChatService starts before summarizing. Summarization is best-effort:
    # a call cut off here leaves the history unsummarized for this turn.
    SUMMARIZATION_TIMEOUT_S: float = Field(default=20.0, gt=0)
    # Extracting durable user facts from conversations (application/services/
    # user_memory_extraction.py; services/juris-api/docs/user-memory.md).
    MEMORY_EXTRACTION_MODEL: str = Field(
        default_factory=lambda: llm_spec().defaults.internal.memory_extraction_model
    )
    BRAVE_API_KEY: SecretStr | None = None

    # The catalog's cost-gated models (cost_gated in
    # llm_providers.yaml) are listed but can't be picked by users
    # until this is on. An admin may still make one the global default.
    LLM_COST_GATED_MODELS_ENABLED: bool = False

    # Transport timeouts of every hosted LLM HTTP call, set per
    # request (adapters/clients/llm/http_timeouts.py). Separate from the
    # turn's deadline (LLM_PROVIDERS turn_deadline_s), which cancels a call
    # still running when the turn's time is up. Read: the longest wait for
    # a non-streamed answer (a reasoning model sends nothing until it is
    # done). Stream idle: the longest gap between two streamed chunks.
    LLM_HTTP_CONNECT_TIMEOUT_S: float = Field(default=10.0, gt=0)
    LLM_HTTP_READ_TIMEOUT_S: float = Field(default=90.0, gt=0)
    # TODO(JA-125): a streaming reasoning model can send nothing for longer
    # than this while it reasons (some stream no reasoning text), so a
    # streamed call to one needs provider heartbeats (keep-alive chunks
    # counted as activity) or a longer idle limit. Nothing streams from a
    # model today: agents decide through one structured, non-streamed call.
    LLM_HTTP_STREAM_IDLE_TIMEOUT_S: float = Field(default=30.0, gt=0)

    # The providers (llm_providers.yaml). JSON in env selects and tunes them:
    # {"<provider>": {"turn_deadline_s": 120}}; a provider left out is off,
    # a field left out keeps the spec's. Their models are pulled from each
    # provider's list (llm_provider_models, LLMModelSyncService).
    LLM_PROVIDERS: dict[str, ProviderSpec] = Field(default_factory=default_llm_providers)

    # Models a provider lists that can't serve a chat role (image, speech,
    # embedding, guard models): a model whose id contains one of these
    # (case-insensitive) is left out of the model list. JSON list in env;
    # replaces the default whole. Reviewed against the providers' lists
    # (docs/configuration.md, "Model list").
    LLM_MODEL_EXCLUDE_PATTERNS: list[str] = Field(
        default_factory=lambda: [
            "imagine",
            "whisper",
            "tts",
            "orpheus",
            "voice",
            "embed",
            "guard",
            "multi-agent",
            "vision-only",
        ]
    )

    # What known models can do (llm_providers.yaml): mainly whether a
    # role's reasoning_effort is sent. Not a restriction: a model's check
    # decides whether it can serve a role. JSON
    # in env, {"provider": {"model": {"supports_structured_output": true,
    # "reasoning": false, "supports_reasoning_effort": false}}}. Replaces the
    # default catalog whole.
    LLM_MODEL_CATALOG: dict[str, dict[str, ModelCapabilities]] = Field(
        default_factory=default_model_catalog
    )

    # Bootstrap values of the two LLM roles (core/llm_roles.py), used until
    # an admin stores llm.routing / llm.query. A role's model defaults to
    # its provider's default (default_model_for()).
    # Defaults: both on the local model, so a fresh deployment needs no key.
    LLM_ROUTING_PROVIDER: str = LOCAL_PROVIDER
    LLM_ROUTING_MODEL: str | None = None
    # Sent only to a model that takes it (catalog supports_reasoning_effort).
    # Planning is a short structured decision: low by default.
    LLM_ROUTING_REASONING_EFFORT: ReasoningEffort | None = "low"
    LLM_QUERY_PROVIDER: str = LOCAL_PROVIDER
    LLM_QUERY_MODEL: str | None = None
    # None: the provider's default for the model.
    LLM_QUERY_REASONING_EFFORT: ReasoningEffort | None = None

    # Per-user model picks (user_llm_role_settings), from the global model
    # list (llm_provider_models). Off: picks are ignored, not deleted, and
    # every turn uses the global defaults. Runtime setting llm.user_overrides_enabled; this is its
    # bootstrap value (a value saved in system_settings still wins).
    LLM_USER_OVERRIDES_ENABLED: bool = True

    # LangSmith: LANGSMITH_TRACING is the only switch. The SDK's own
    # LANGSMITH_TRACING_V2 is overwritten from it (adapters/observability/
    # langsmith.py). When on, prompts, answers and error text are hidden.
    LANGSMITH_TRACING: bool = False
    LANGSMITH_API_KEY: SecretStr | None = None
    LANGSMITH_PROJECT: str = "juris-ai"
    LANGSMITH_ENDPOINT: str = "https://api.smith.langchain.com"

    @property
    def agent_local_failover(self) -> bool:
        """Whether agents fall back to the local model when their provider is unavailable."""
        return self.LLM_LOCAL != "none"

    # -- the provider spec's env vars ------------------------------------------

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            env_settings,
            _ProviderEnv(settings_cls),
            dotenv_settings,
            file_secret_settings,
        )

    @model_validator(mode="before")
    @classmethod
    def _collect_provider_env(cls, data: Any) -> Any:
        """Move the env vars the spec names (those that aren't fields) to LLM_PROVIDER_ENV."""

        if not isinstance(data, dict):
            return data
        names = llm_spec().env_names - set(cls.model_fields)
        found = {name: data[name] for name in names if data.get(name) not in (None, "")}
        rest = {name: value for name, value in data.items() if name not in names}
        return {**rest, "LLM_PROVIDER_ENV": {**rest.get("LLM_PROVIDER_ENV", {}), **found}}

    @field_validator("LLM_PROVIDER_ENV", mode="before")
    @classmethod
    def _env_values_as_text(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        return {
            name: item if isinstance(item, SecretStr) else str(item) for name, item in value.items()
        }

    @field_validator("LLM_PROVIDERS", mode="before")
    @classmethod
    def _fill_providers_from_spec(cls, value: Any) -> Any:
        return with_spec_defaults(value)

    @model_validator(mode="after")
    def _providers_and_models_exist(self) -> LLMSettings:
        if LOCAL_PROVIDER not in self.LLM_PROVIDERS:
            raise ValueError(f"LLM_PROVIDERS must keep {LOCAL_PROVIDER!r}: every role falls back")
        for name in ("LLM_ROUTING_PROVIDER", "LLM_QUERY_PROVIDER"):
            provider = getattr(self, name)
            if provider not in self.LLM_PROVIDERS:
                raise ValueError(
                    f"{name}: {provider!r} is not one of {', '.join(self.LLM_PROVIDERS)}"
                )
        # Any provider of the spec: LLM_PROVIDERS may leave it out of the roles.
        failover = self.PLANNER_FAILOVER_PROVIDER
        if failover and (
            failover not in llm_spec().provider_ids or not self.provider(failover).needs_key
        ):
            raise ValueError(
                f"PLANNER_FAILOVER_PROVIDER: {failover!r} is not a provider that takes a key"
            )
        internal = llm_spec().entry(self.internal_provider)
        known = {model.id for model in internal.models}
        chosen = {
            "JUDGE_MODEL": self.JUDGE_MODEL,
            "SUMMARIZATION_MODEL": self.SUMMARIZATION_MODEL,
            "MEMORY_EXTRACTION_MODEL": self.MEMORY_EXTRACTION_MODEL,
            internal.default_model_env or "default_model": self.default_model_for(internal.id),
        }
        for name, model in chosen.items():
            if model not in known:
                raise ValueError(
                    f"{name}: {model!r} is not a {internal.label} model in the provider spec "
                    f"({', '.join(sorted(known))})"
                )
        return self

    @property
    def internal_provider(self) -> str:
        """The provider of the internal calls while its key works."""

        return llm_spec().defaults.internal.provider

    def provider_env(self, name: str | None) -> str | None:
        """An env var the spec names, or None when unset: a settings field, or LLM_PROVIDER_ENV."""

        if name is None:
            return None
        if name in type(self).model_fields:
            value = getattr(self, name)
            return None if value is None else str(value)
        secret = self.LLM_PROVIDER_ENV.get(name)
        return secret.get_secret_value() if secret is not None else None

    def provider(self, provider: str) -> ProviderSpec:
        # An internal or failover provider switched off by LLM_PROVIDERS is
        # still in the spec.
        return self.LLM_PROVIDERS.get(provider) or llm_spec().entry(provider).provider()

    @property
    def quota_exempt_providers(self) -> frozenset[str]:
        """Providers whose calls don't count toward users' quotas (core/quota.py)."""

        spec = {entry.id: entry for entry in llm_spec().providers}
        return frozenset(
            name
            for name, info in {**spec, **self.LLM_PROVIDERS}.items()
            if not info.counts_toward_quota
        )

    def api_key_for(self, provider: str) -> SecretStr | None:
        key = self.provider_env(self.provider(provider).api_key_env)
        return SecretStr(key) if key else None

    def base_url_for(self, provider: str) -> str:
        spec = self.provider(provider)
        return self.provider_env(spec.base_url_env) or spec.base_url

    def adapter_options_for(self, provider: str) -> dict[str, Any]:
        """The provider's adapter options, each replaced by its env var when set."""

        spec = self.provider(provider)
        overrides = {option: self.provider_env(name) for option, name in spec.options_env.items()}
        return spec.options | {name: value for name, value in overrides.items() if value}

    def default_model_for(self, provider: str) -> str:
        """A provider's default model: the one a role gets with no model set."""

        spec = self.provider(provider)
        model = self.provider_env(spec.default_model_env) or spec.default_model
        if model is None:
            raise ValueError(f"{provider}: no default_model")
        return model

    @property
    def llm_routing_role(self) -> dict[str, object]:
        """llm.routing's env/default value (LLM_ROUTING_*)."""

        return {
            "provider": self.LLM_ROUTING_PROVIDER,
            "model": self.LLM_ROUTING_MODEL or self.default_model_for(self.LLM_ROUTING_PROVIDER),
            "temperature": None,
            "max_tokens": None,
            "reasoning_effort": self.LLM_ROUTING_REASONING_EFFORT,
        }

    @property
    def llm_query_role(self) -> dict[str, object]:
        """llm.query's env/default value (LLM_QUERY_*)."""

        return {
            "provider": self.LLM_QUERY_PROVIDER,
            "model": self.LLM_QUERY_MODEL or self.default_model_for(self.LLM_QUERY_PROVIDER),
            "temperature": None,
            "max_tokens": None,
            "reasoning_effort": self.LLM_QUERY_REASONING_EFFORT,
        }

    @property
    def brave_api_key(self) -> str | None:
        return self.BRAVE_API_KEY.get_secret_value() if self.BRAVE_API_KEY else None

    @property
    def langsmith_key(self) -> str | None:
        return self.LANGSMITH_API_KEY.get_secret_value() if self.LANGSMITH_API_KEY else None


# core can't read the spec: tell it what a RuntimeConfig built without one uses.
set_default_local_model(_local_model())
