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

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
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


# -- per-user roles (user_llm_role_settings) ---------------------------------------


class RoleSourceEnum(StrEnum):
    """Where a turn's role config came from."""

    USER = "user"  # the user's own choice
    GLOBAL = "global"  # an admin's system_settings value
    ENV = "env"  # the deployment's env or code default


class RoleFallbackEnum(StrEnum):
    """Why a user's own choice wasn't used for a turn (the global one was)."""

    NO_KEY = "no_key"  # no API key for its provider is available to the user
    MODEL_NOT_ALLOWED = "model_not_allowed"  # not in llm.user_allowed_models now


@dataclass(frozen=True, slots=True)
class EffectiveRole:
    config: LLMRoleConfig
    source: RoleSourceEnum
    fallback_reason: RoleFallbackEnum | None = None


def user_model_allowed(
    allowed: Mapping[str, tuple[str, ...]] | None,
    provider: str,
    model: str,
    *,
    in_catalog: Callable[[str, str], bool],
    structured_output: Callable[[str, str], bool],
) -> bool:
    """
    Whether a user may pick ``provider``/``model`` for a role: in the catalog,
    in llm.user_allowed_models (None: every catalog model), and with
    structured output (the planner and the agents only call
    generate_structured()).
    """

    if not in_catalog(provider, model) or not structured_output(provider, model):
        return False
    return allowed is None or model in allowed.get(provider, ())


def resolve_user_role(
    *,
    global_role: EffectiveRole,
    user_config: LLMRoleConfig | None,
    overrides_enabled: bool,
    model_allowed: Callable[[str, str], bool],
    key_available: Callable[[str], bool],
) -> EffectiveRole:
    """
    The role a user's turn runs with: their own choice while
    llm.user_overrides_enabled, if its model is still allowed and a key for
    its provider is available to them; otherwise the global role, with the
    reason. Never fails: a choice that can't be used falls back.
    """

    if user_config is None or not overrides_enabled:
        return global_role
    if not model_allowed(user_config.provider, user_config.model):
        return replace(global_role, fallback_reason=RoleFallbackEnum.MODEL_NOT_ALLOWED)
    if user_config.provider != "local" and not key_available(user_config.provider):
        return replace(global_role, fallback_reason=RoleFallbackEnum.NO_KEY)
    return EffectiveRole(config=user_config, source=RoleSourceEnum.USER)
