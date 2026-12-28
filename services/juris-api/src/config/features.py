"""
Feature configuration: whether the deployment uses RAG, and where the
planner's LLM runs.

Read once at startup into Settings.features and injected through wiring/
(the single guard point for each flag); nothing else reads these
environment variables. Changing them needs a restart: models are built
or skipped when the app starts. The defaults (RAG on, default routing)
are the behaviour the system had before these flags existed.

Both RAG modes are supported product configurations; see
services/juris-api/docs/configuration.md. Cross-checks that involve other settings
sections are in Settings.validate_feature_flags().
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from config.base import BaseAppSettings


class FeatureSettings(BaseAppSettings):
    # true (default): hybrid retrieval over the indexed library, reranker,
    # evidence-coverage judge, embedding-scored answer checks, user memory.
    # false: none of that is built or loaded; the "retriever" tool is not
    # registered (wiring/factories/clients.py, tools.py, executor.py), and
    # answers are general information, labeled as such.
    RAG_ENABLED: bool = True
    # default: the planner's normal path (local model first, then
    # PLANNER_FAILOVER_PROVIDER). local: the local model only; when it is
    # down or slow the request fails with PLANNING_LOCAL_MODEL_UNAVAILABLE
    # unless LOCAL_ROUTING_FALLBACK_TO_REMOTE.
    ROUTING_LLM_PROVIDER: Literal["default", "local"] = "default"
    LOCAL_ROUTING_FALLBACK_TO_REMOTE: bool = False
    # Load the embedding and reranker models at startup when RAG is on
    # (the behaviour before runtime settings). false: build them on first
    # use. Startup-only.
    RAG_PRELOAD: bool = True
    # The startup model warm-up (wiring/rag_runtime.py RagRuntime.warm_up)
    # is tried this many times, RAG_WARM_UP_RETRY_S apart, before the models
    # are left to load on first use. A container restarted as the host
    # resumes can start before DNS works (2026-12-08: the warm-up failed and
    # the first chat turn loaded the models itself).
    RAG_WARM_UP_ATTEMPTS: int = Field(default=3, ge=1)
    RAG_WARM_UP_RETRY_S: float = Field(default=20.0, ge=0)
    # /chat/stream: send progress events, then the answer's PII-redacted
    # draft as soon as the agent produces it (before the answer gate and
    # the harmful-content judge), and a `correction` event if those checks
    # change it. false (default): the reviewed answer only, as before.
    CHAT_PROVISIONAL_STREAM: bool = False
    # Chat turn lifecycle (messages-design §4.2): the user message and a
    # `streaming` assistant message are committed when the turn opens, and
    # the assistant message is finalized as complete, failed or cancelled,
    # so a failed or abandoned turn stays in history. false (default): one
    # commit at the end, a failed turn is rolled back, as before.
    CHAT_TURN_LIFECYCLE_ENABLED: bool = False

    # Runtime settings (config/runtime_settings.py, system_settings table).
    # Comma-separated registry keys the database may not override, e.g.
    # "rag.enabled,routing.provider": their env/default value always wins
    # and the admin API refuses to change them.
    RUNTIME_SETTINGS_LOCKED: str = ""
    # How long a worker serves its cached settings before re-reading them;
    # writes also notify every worker at once (Postgres LISTEN/NOTIFY).
    RUNTIME_SETTINGS_TTL_S: float = Field(default=30.0, gt=0)

    @model_validator(mode="after")
    def _fallback_needs_local_routing(self) -> FeatureSettings:
        if self.LOCAL_ROUTING_FALLBACK_TO_REMOTE and self.ROUTING_LLM_PROVIDER != "local":
            raise ValueError(
                "LOCAL_ROUTING_FALLBACK_TO_REMOTE=true only applies with "
                "ROUTING_LLM_PROVIDER=local; with the default routing the planner "
                "already fails over per PLANNER_FAILOVER_PROVIDER."
            )
        return self

    @property
    def locked_keys(self) -> frozenset[str]:
        return frozenset(
            key.strip() for key in self.RUNTIME_SETTINGS_LOCKED.split(",") if key.strip()
        )

    @property
    def local_routing(self) -> bool:
        return self.ROUTING_LLM_PROVIDER == "local"
