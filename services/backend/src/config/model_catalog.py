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
- Anthropic (platform.claude.com/docs/en/about-claude/models/overview,
  /build-with-claude/effort, /about-claude/pricing; read 2026-12-25):
  claude-sonnet-5-6, claude-opus-5-6, claude-fable-5-2 and
  claude-haiku-5-5 all take output_config.effort low|medium|high|xhigh|max
  (API default medium, high on Fable 5.2) and output_config.format
  json_schema (structured outputs). Thinking is adaptive (always on, except
  Haiku 5.5 where it is on by default) and counts toward max_tokens, so the
  output cap leaves room for it (config/model_budget.py). 1M context,
  128K max output each. Opus and Fable are cost_gated (users can't pick
  them until LLM_COST_GATED_MODELS_ENABLED). Prices are the base
  per-million-token rates (Haiku 5.5's for prompts up to 100k tokens;
  $0.50/$2.50 beyond).
- Local (Ollama): the local client enforces the schema while decoding.
  Thinking is llm.local.think, not reasoning_effort.
"""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, model_validator

from core.dto.inference import BASIC_REASONING_EFFORTS, REASONING_EFFORTS, ReasoningEffort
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
    reasoning_efforts: tuple[ReasoningEffort, ...] = BASIC_REASONING_EFFORTS
    # What a role with no reasoning_effort of its own runs at (None: the
    # provider's default). Never overrides a value a role sets.
    default_reasoning_effort: ReasoningEffort | None = None
    # USD per million tokens (base rate, no caching), for the model picker's
    # price hint; None: not shown (local, or not stated here).
    input_price_per_mtok: float | None = None
    output_price_per_mtok: float | None = None
    # Expensive: listed, but users can pick it only while
    # LLM_COST_GATED_MODELS_ENABLED (application/services/user_llm_settings.py).
    cost_gated: bool = False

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


def _claude(
    input_price: float, output_price: float, *, cost_gated: bool = False
) -> ModelCapabilities:
    return ModelCapabilities(
        supports_structured_output=True,
        reasoning=True,
        supports_reasoning_effort=True,
        reasoning_efforts=REASONING_EFFORTS,
        default_reasoning_effort="low",
        input_price_per_mtok=input_price,
        output_price_per_mtok=output_price,
        cost_gated=cost_gated,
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
        "anthropic": {
            "claude-sonnet-5-6": _claude(2.0, 10.0),
            "claude-haiku-5-5": _claude(0.10, 0.50),
            "claude-opus-5-6": _claude(4.0, 20.0, cost_gated=True),
            "claude-fable-5-2": _claude(8.0, 40.0, cost_gated=True),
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
