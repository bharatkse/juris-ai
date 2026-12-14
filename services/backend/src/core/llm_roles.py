"""
LLM roles: which provider and model does each kind of LLM work.

- ``routing``: the planner's primary client (what to do).
- ``query``: the agents' client (the answer).

Each role is a runtime setting (llm.routing, llm.query in
config/runtime_settings.py), pinned per turn with the rest of
core.runtime_config, so a change applies from the next turn without a
restart. Wiring resolves a role to a client on every call
(wiring/factories/llm_resolver.py RoleBoundLLMClient). Judges, guardrails,
summarization and memory extraction are not roles: they stay on Groq
(review R17).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, cast

from core.dto.inference import ReasoningEffort


class LLMRoleEnum(StrEnum):
    ROUTING = "routing"
    QUERY = "query"


@dataclass(frozen=True, slots=True)
class LLMRoleConfig:
    provider: str
    model: str
    # None: the caller's own value. Set: temperature replaces the caller's;
    # max_tokens caps it (the smaller of the two applies).
    temperature: float | None = None
    max_tokens: int | None = None
    # Sent only when the model takes it (LLM_MODEL_CATALOG entry with
    # supports_reasoning_effort); otherwise ignored. None: provider default.
    reasoning_effort: ReasoningEffort | None = None

    @classmethod
    def from_value(cls, value: Mapping[str, Any]) -> LLMRoleConfig:
        """From a validated settings value (a JSON object)."""

        return cls(
            provider=value["provider"],
            model=value["model"],
            temperature=value.get("temperature"),
            max_tokens=value.get("max_tokens"),
            reasoning_effort=cast("ReasoningEffort | None", value.get("reasoning_effort")),
        )

    def to_value(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "reasoning_effort": self.reasoning_effort,
        }
