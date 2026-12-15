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
  take reasoning_effort (4.5-4.7 default high, 4.3 default low).
  grok-4.20-0309-reasoning reasons but its page doesn't state
  reasoning_effort, so it is never sent one. Excluded: grok-imagine-*
  (image/video) and grok-4.20-multi-agent-0309 (Responses API only).
- Local (Ollama): the local client enforces the schema while decoding.
  Thinking is llm.local.think, not reasoning_effort.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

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


_STRUCTURED = ModelCapabilities(supports_structured_output=True)
_REASONING_WITH_EFFORT = ModelCapabilities(
    supports_structured_output=True, reasoning=True, supports_reasoning_effort=True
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
            "grok-4.3": _REASONING_WITH_EFFORT,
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
    catalog: dict[str, dict[str, ModelCapabilities]], provider: str, model: str
) -> ModelCapabilities | None:
    """A model's entry, or None when the catalog doesn't list it."""

    return catalog.get(provider, {}).get(model)
