"""
LLM roles: which provider and model does each kind of LLM work.

- ``routing``: the planner's primary client (what to do).
- ``query``: the agents' client (the answer).

Each role is a runtime setting (llm.routing, llm.query in
config/runtime_settings.py), pinned per turn with the rest of
core.runtime_config, so a change applies from the next turn without a
restart. A role's model may be ``"latest"`` (a hosted provider's newest
ready model); resolve_role() turns it, and a user's own pick, into the
concrete model a turn runs with (wiring/llm_turn_config.py). Wiring
resolves a role to a client on every call (wiring/factories/llm_resolver.py
RoleBoundLLMClient). Judges, guardrails, summarization and memory
extraction are not roles: they run on LLMResolver.internal().
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any, cast

from core.dto.inference import ReasoningEffort
from core.llm_models import (
    LATEST_MODEL,
    LOCAL_PROVIDER,
    CatalogModel,
    KeyStatusEnum,
    KeyStatuses,
    ModelCatalog,
    ModelStatusEnum,
)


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


# -- resolution (a user's pick, the global default, the local fallback) -----------


class RoleSourceEnum(StrEnum):
    """Where a turn's role model came from."""

    USER = "user"  # the user's own pick
    GLOBAL = "global"  # the global default (llm.routing / llm.query)
    FALLBACK = "fallback"  # neither could be used: the local default model


class RoleFallbackEnum(StrEnum):
    """Why the user's pick, or else the global default, wasn't used for a turn."""

    NO_KEY = "no_key"  # its provider has no key
    KEY_INVALID = "key_invalid"  # its provider's stored key can't be opened
    MODEL_RETIRED = "model_retired"  # the provider no longer lists it
    MODEL_NOT_READY = "model_not_ready"  # not checked yet, its check failed, or unknown
    NO_READY_MODEL = "no_ready_model"  # "latest", and the provider has no ready model
    # A user's pick of a cost-gated model while those are off
    # (LLM_COST_GATED_MODELS_ENABLED), or a model the catalog doesn't allow
    # for the role.
    MODEL_DISABLED = "model_disabled"


@dataclass(frozen=True, slots=True)
class EffectiveRole:
    config: LLMRoleConfig
    source: RoleSourceEnum
    # The global model in use (llm_provider_models id), when it is one.
    model_id: str | None = None
    # The user's pick for the role, used or not (None: they follow the default).
    picked_model_id: str | None = None
    # The first link of the chain that couldn't be used, and why.
    fallback_reason: RoleFallbackEnum | None = None


def _unusable(model: CatalogModel, keys: KeyStatuses) -> RoleFallbackEnum | None:
    if model.provider != LOCAL_PROVIDER:
        key = keys.get(model.provider, KeyStatusEnum.NONE)
        if key is KeyStatusEnum.NONE:
            return RoleFallbackEnum.NO_KEY
        if key is KeyStatusEnum.INVALID:
            return RoleFallbackEnum.KEY_INVALID
    if model.status is ModelStatusEnum.RETIRED:
        return RoleFallbackEnum.MODEL_RETIRED
    if model.status is not ModelStatusEnum.READY:
        return RoleFallbackEnum.MODEL_NOT_READY
    return None


def _global_default(
    role: LLMRoleConfig,
    catalog: ModelCatalog,
    keys: KeyStatuses,
    not_for_role: frozenset[tuple[str, str]],
) -> CatalogModel | RoleFallbackEnum | LLMRoleConfig:
    """The global default's model, or why it can't be used."""

    if role.provider == LOCAL_PROVIDER:
        # The local default needs no key and no check: it is the fallback too.
        return role
    key = keys.get(role.provider, KeyStatusEnum.NONE)
    if key is KeyStatusEnum.NONE:
        return RoleFallbackEnum.NO_KEY
    if key is KeyStatusEnum.INVALID:
        return RoleFallbackEnum.KEY_INVALID
    if role.model == LATEST_MODEL:
        latest = catalog.latest(role.provider, without=not_for_role)
        return RoleFallbackEnum.NO_READY_MODEL if latest is None else latest
    if (role.provider, role.model) in not_for_role:
        return RoleFallbackEnum.MODEL_DISABLED
    model = catalog.find(role.provider, role.model)
    if model is None:
        return RoleFallbackEnum.MODEL_NOT_READY
    return _unusable(model, keys) or model


def resolve_role(
    *,
    role: LLMRoleConfig,
    local_model: str,
    pick_id: str | None,
    catalog: ModelCatalog,
    keys: KeyStatuses,
    disabled: frozenset[tuple[str, str]] = frozenset(),
    not_for_role: frozenset[tuple[str, str]] = frozenset(),
) -> EffectiveRole:
    """
    The role a turn runs with: the user's pick (``pick_id``; None: no pick,
    or picks are off), else the global default (``role``: a fixed model or
    "latest"), else the local default model. A link that can't be used (no
    or unreadable key, retired, not ready, no ready model for "latest") is
    skipped, and the first one's reason is reported. A pick of a model that
    no longer exists counts as no pick. The global role's tuning
    (temperature, max tokens, reasoning effort) is kept whatever model
    runs. Never fails, never calls a provider: database and key state only.
    ``disabled``: (provider, model) pairs a user may not run (cost-gated
    while those are off); a pick of one falls back with MODEL_DISABLED.
    ``not_for_role``: pairs the catalog keeps from this role (enabled false,
    or roles without it), for a pick and the global default alike.
    """

    reason: RoleFallbackEnum | None = None
    if pick_id is not None and (picked := catalog.get(pick_id)) is not None:
        reason = (
            RoleFallbackEnum.MODEL_DISABLED
            if (picked.provider, picked.model) in disabled | not_for_role
            else _unusable(picked, keys)
        )
        if reason is None:
            return EffectiveRole(
                config=replace(role, provider=picked.provider, model=picked.model),
                source=RoleSourceEnum.USER,
                model_id=picked.id,
                picked_model_id=pick_id,
            )
    chosen = _global_default(role, catalog, keys, not_for_role)
    if isinstance(chosen, CatalogModel):
        return EffectiveRole(
            config=replace(role, provider=chosen.provider, model=chosen.model),
            source=RoleSourceEnum.GLOBAL,
            model_id=chosen.id,
            picked_model_id=pick_id,
            fallback_reason=reason,
        )
    if isinstance(chosen, LLMRoleConfig):
        local = catalog.find(chosen.provider, chosen.model)
        return EffectiveRole(
            config=chosen,
            source=RoleSourceEnum.GLOBAL,
            model_id=local.id if local is not None else None,
            picked_model_id=pick_id,
            fallback_reason=reason,
        )
    fallback = replace(role, provider=LOCAL_PROVIDER, model=local_model)
    local = catalog.find(LOCAL_PROVIDER, local_model)
    return EffectiveRole(
        config=fallback,
        source=RoleSourceEnum.FALLBACK,
        model_id=local.id if local is not None else None,
        picked_model_id=pick_id,
        fallback_reason=reason or chosen,
    )
