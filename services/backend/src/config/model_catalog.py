"""
What a model can do (LLM_MODEL_CATALOG): the types and lookups. The models
themselves are in llm_providers.yaml, with where each fact was read.

Default effort: a hosted reasoning model that takes a reasoning effort runs
at its default_reasoning_effort ("low" for all of them today) unless a role
sets one (applied when a turn's roles are resolved,
application/services/user_llm_settings.py). Planning and an agent's decision
are short structured answers.
"""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, model_validator

from core.dto.inference import BASIC_REASONING_EFFORTS, ReasoningEffort
from core.llm_roles import LLMRoleEnum


class ModelCapabilities(BaseModel):
    """What one catalog model can do."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    # Shown instead of the model id when set.
    label: str | None = None
    # False: kept off the model list and refused for every role.
    enabled: bool = True
    # The LLM roles it may serve.
    roles: tuple[LLMRoleEnum, ...] = tuple(LLMRoleEnum)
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

    def serves(self, role: LLMRoleEnum) -> bool:
        return self.enabled and role in self.roles

    def accepts_reasoning_effort(self, effort: ReasoningEffort | None) -> bool:
        """Whether ``effort`` may be sent to this model."""

        return (
            effort is not None
            and self.supports_reasoning_effort
            and effort in self.reasoning_efforts
        )


def default_model_catalog() -> dict[str, dict[str, ModelCapabilities]]:
    # Imported here: llm_providers builds on ModelCapabilities.
    from config.llm_providers import llm_spec

    return {
        entry.id: {
            model.id: model.capabilities() for model in entry.models if not model.budget_only
        }
        for entry in llm_spec().providers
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
