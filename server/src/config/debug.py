"""
Temporary debug switches: RAG on/off and where the planner's LLM runs.

Read once into Settings.debug and injected through wiring/; nothing
else reads these environment variables. The defaults are the normal
behaviour, so unsetting every variable here reverts the debug mode.
The ready-made profile is server/.env.debug-local (make server-run-debug).

Cross-checks that involve other sections (the planner failover provider,
general-knowledge answers) are in Settings.validate_debug_flags().
"""

from __future__ import annotations

from typing import Literal

from pydantic import model_validator

from config.base import BaseAppSettings


class DebugModeSettings(BaseAppSettings):
    # false: no retrieval, reranker, seed retrieval, coverage judge or
    # embedding model; the "retriever" tool is not registered, so neither
    # the planner nor an agent sees it (wiring/factories/clients.py,
    # tools.py, executor.py).
    RAG_ENABLED: bool = True
    # default: the planner's normal path (local model first, then
    # PLANNER_FAILOVER_PROVIDER). local: the local model only; when it
    # is down or slow the request fails with PLANNING_LOCAL_MODEL_UNAVAILABLE
    # unless LOCAL_ROUTING_FALLBACK_TO_REMOTE.
    ROUTING_LLM_PROVIDER: Literal["default", "local"] = "default"
    LOCAL_ROUTING_FALLBACK_TO_REMOTE: bool = False

    @model_validator(mode="after")
    def _fallback_needs_local_routing(self) -> DebugModeSettings:
        if self.LOCAL_ROUTING_FALLBACK_TO_REMOTE and self.ROUTING_LLM_PROVIDER != "local":
            raise ValueError(
                "LOCAL_ROUTING_FALLBACK_TO_REMOTE=true only applies with "
                "ROUTING_LLM_PROVIDER=local; with the default routing the planner "
                "already fails over per PLANNER_FAILOVER_PROVIDER."
            )
        return self

    @property
    def local_routing(self) -> bool:
        return self.ROUTING_LLM_PROVIDER == "local"

    @property
    def temporary_flags(self) -> tuple[str, ...]:
        """The warnings for each flag that is off its default."""

        flags: list[str] = []
        if not self.RAG_ENABLED:
            flags.append("TEMPORARY: RAG disabled")
        if self.local_routing:
            flags.append("TEMPORARY: routing on local LLM")
        return tuple(flags)
