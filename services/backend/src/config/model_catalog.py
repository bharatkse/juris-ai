"""
The models an LLM role may name (LLM_MODEL_CATALOG), with what each can do.

Capabilities, as each provider documents them (read 2026-12-14):

- Groq (console.groq.com/docs/models, /docs/structured-outputs): gpt-oss-120b
  and gpt-oss-20b support JSON Schema mode and are reasoning models that take
  reasoning_effort low|medium|high (default medium; the SDK's
  completion_create_params). llama-3.3-70b-versatile has JSON Object mode
  only, no json_schema, so it can serve no role and is not listed.
- xAI (docs.grok.com/developers/models/<id>): every listed model has
  "Structured outputs: Yes". grok-4.3 to grok-4.7 are reasoning models that
  take reasoning_effort (4.5-4.7 default high, 4.3 default low;
  docs.grok.com/docs/guides/reasoning, read 2026-12-16: 4.5-4.7 take
  low|medium|high (4.6+ also xhigh), 4.3 takes none|low|medium, "high" is
  "available on grok-4.5 and later"). grok-4.20-0309-reasoning reasons but
  its page doesn't state reasoning_effort, so it is never sent one; nor is
  any *-non-reasoning model. Excluded: grok-imagine-*
  (image/video) and grok-4.20-multi-agent-0309 (Responses API only).

Default effort: a hosted reasoning model that takes reasoning_effort runs
at "low" unless a role sets one (default_reasoning_effort, applied when a
turn's roles are resolved, application/services/user_llm_settings.py).
Planning and an agent's decision are short structured answers; at xAI's
default "high", grok-4.7 used more than 41 s for one agent decision and
the turn ran out of time (trace 8ea8df88, 2026-12-16).
- Local (Ollama): the local client enforces the schema while decoding.
  Thinking is llm.local.think, not reasoning_effort.
"""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, model_validator

from core.dto.inference import REASONING_EFFORTS, ReasoningEffort
from core.enums import GroqModelEnum, LLMMODELEnum


class ModelCapabilities(BaseModel):
    """What one catalog model can do."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    # response_format json_schema. Both roles need it: the planner and the
    # agents (AgentDecision) only ever call generate_structured().
    supports_structured_output: bool
    reasoning: bool = False
    # Whether the provider accepts reasoning_effort for this model. Only
    # then is a role's reasoning_effort sent.
    supports_reasoning_effort: bool = False
    # The values the model accepts; a role's value outside them is not sent.
    reasoning_efforts: tuple[ReasoningEffort, ...] = REASONING_EFFORTS
    # What a role with no reasoning_effort of its own runs at (None: the
    # provider's default). Never overrides a value a role sets.
    default_reasoning_effort: ReasoningEffort | None = None

    @model_validator(mode="after")
    def _default_effort_is_accepted(self) -> ModelCapabilities:
        if self.default_reasoning_effort is None:
            return self
        if not self.supports_reasoning_effort:
            raise ValueError("default_reasoning_effort needs supports_reasoning_effort")
        if self.default_reasoning_effort not in self.reasoning_efforts:
            raise ValueError("default_reasoning_effort must be one of reasoning_efforts")
        return self

    def accepts_reasoning_effort(self, effort: ReasoningEffort | None) -> bool:
        """Whether ``effort`` may be sent to this model."""

        return (
            effort is not None
            and self.supports_reasoning_effort
            and effort in self.reasoning_efforts
        )


_STRUCTURED = ModelCapabilities(supports_structured_output=True)
_REASONING_WITH_EFFORT = ModelCapabilities(
    supports_structured_output=True,
    reasoning=True,
    supports_reasoning_effort=True,
    default_reasoning_effort="low",
)


def default_model_catalog() -> dict[str, dict[str, ModelCapabilities]]:
    return {
        "groq": {
            GroqModelEnum.GPT_OSS_120B.value: _REASONING_WITH_EFFORT,
            GroqModelEnum.GPT_OSS_20B.value: _REASONING_WITH_EFFORT,
        },
        "xai": {
            "grok-4.7": _REASONING_WITH_EFFORT,
            "grok-4.6": _REASONING_WITH_EFFORT,
            "grok-4.5": _REASONING_WITH_EFFORT,
            "grok-4.3": ModelCapabilities(
                supports_structured_output=True,
                reasoning=True,
                supports_reasoning_effort=True,
                reasoning_efforts=("low", "medium"),
                default_reasoning_effort="low",
            ),
            "grok-4.20-0309-reasoning": ModelCapabilities(
                supports_structured_output=True, reasoning=True
            ),
            "grok-4.20-0309-non-reasoning": _STRUCTURED,
        },
        "local": {
            LLMMODELEnum.QWEN3_8B.value: _STRUCTURED,
            LLMMODELEnum.QWEN3_4B.value: _STRUCTURED,
        },
    }


def capabilities_for(
    catalog: Mapping[str, Mapping[str, ModelCapabilities]], provider: str, model: str
) -> ModelCapabilities | None:
    """A model's entry, or None when the catalog doesn't list it."""

    return catalog.get(provider, {}).get(model)


def sendable_reasoning_effort(
    catalog: Mapping[str, Mapping[str, ModelCapabilities]],
    provider: str,
    model: str,
    effort: ReasoningEffort | None,
) -> ReasoningEffort | None:
    """
    The reasoning_effort to send to (provider, model): ``effort`` when the
    catalog lists the model as taking that value, else None (send none).
    A model the catalog doesn't list is never sent one.
    """

    entry = capabilities_for(catalog, provider, model)
    return effort if entry is not None and entry.accepts_reasoning_effort(effort) else None


def with_default_reasoning_effort(
    catalog: Mapping[str, Mapping[str, ModelCapabilities]],
    provider: str,
    model: str,
    effort: ReasoningEffort | None,
) -> ReasoningEffort | None:
    """
    A role's effort for (provider, model): its own when set (it always
    wins), else the model's default_reasoning_effort (None when the
    catalog gives none).
    """

    if effort is not None:
        return effort
    entry = capabilities_for(catalog, provider, model)
    return entry.default_reasoning_effort if entry is not None else None
