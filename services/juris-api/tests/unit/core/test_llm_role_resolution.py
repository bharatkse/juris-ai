"""
The role resolution chain (core/llm_roles.py resolve_role) and "latest"
(core/llm_models.py ModelCatalog): the user's pick, else the global default
(a model or "latest"), else the local default model, with the first link's
reason. Pure: no database, no provider calls.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from core.llm_models import (
    LATEST_MODEL,
    CatalogModel,
    KeyStatusEnum,
    ModelCatalog,
    ModelStatusEnum,
)
from core.llm_roles import LLMRoleConfig, RoleFallbackEnum, RoleSourceEnum, resolve_role

READY = ModelStatusEnum.READY
LOCAL = LLMRoleConfig(provider="local", model="qwen3:8b", temperature=0.2)
KEYS = {"groq": KeyStatusEnum.READY, "xai": KeyStatusEnum.READY}


def _model(
    id_: str,
    model: str,
    *,
    provider: str = "groq",
    status: ModelStatusEnum = READY,
    created: datetime | None = None,
) -> CatalogModel:
    return CatalogModel(
        id=id_, provider=provider, model=model, status=status, provider_created_at=created
    )


def _at(day: int) -> datetime:
    return datetime(2026, 1, day, tzinfo=UTC)


GPT = _model("lpm_gpt", "openai/gpt-oss-120b", created=_at(1))
QWEN = _model("lpm_qwen", "qwen/qwen3-32b", created=_at(5))
GROK = _model("lpm_grok", "grok-4.7", provider="xai", created=_at(3))
LOCAL_ROW = _model("lpm_local", "qwen3:8b", provider="local")
CATALOG = ModelCatalog.of([GPT, QWEN, GROK, LOCAL_ROW])


def _resolve(
    role: LLMRoleConfig = LOCAL,
    *,
    pick: str | None = None,
    catalog: ModelCatalog = CATALOG,
    keys: dict[str, KeyStatusEnum] | None = None,
):
    return resolve_role(
        role=role,
        local_model="qwen3:8b",
        pick_id=pick,
        catalog=catalog,
        keys=KEYS if keys is None else keys,
    )


# -- "latest" --------------------------------------------------------------------


def test_latest_is_the_newest_ready_model_of_the_provider() -> None:
    catalog = ModelCatalog.of(
        [
            GPT,
            QWEN,
            _model("lpm_new_failed", "groq/new", status=ModelStatusEnum.FAILED, created=_at(9)),
            _model(
                "lpm_new_check", "groq/newer", status=ModelStatusEnum.NEEDS_CHECK, created=_at(9)
            ),
            _model("lpm_undated", "zzz/undated"),
        ]
    )
    assert catalog.latest("groq") == QWEN
    assert catalog.is_latest(QWEN) and not catalog.is_latest(GPT)


def test_latest_breaks_a_date_tie_by_model_id_descending_and_ranks_undated_last() -> None:
    a = _model("lpm_a", "a-model", created=_at(2))
    b = _model("lpm_b", "b-model", created=_at(2))
    undated = _model("lpm_z", "z-model")
    assert ModelCatalog.of([a, b, undated]).latest("groq") == b
    assert ModelCatalog.of([undated]).latest("groq") == undated


def test_local_has_no_latest() -> None:
    assert CATALOG.latest("local") is None
    assert ModelCatalog.of([replace(GPT, status=ModelStatusEnum.RETIRED)]).latest("groq") is None


# -- the chain ---------------------------------------------------------------------


def test_with_nothing_set_both_roles_run_the_local_default() -> None:
    role = _resolve()
    assert (role.config, role.source, role.fallback_reason) == (LOCAL, RoleSourceEnum.GLOBAL, None)
    assert role.model_id == "lpm_local"


def test_a_usable_pick_wins_and_keeps_the_global_tuning() -> None:
    role = _resolve(pick="lpm_grok")
    assert role.source is RoleSourceEnum.USER
    assert (role.config.provider, role.config.model) == ("xai", "grok-4.7")
    assert role.config.temperature == 0.2
    assert (role.model_id, role.picked_model_id) == ("lpm_grok", "lpm_grok")


def test_a_global_latest_default_runs_the_newest_ready_model() -> None:
    role = _resolve(LLMRoleConfig(provider="groq", model=LATEST_MODEL))
    assert (role.source, role.model_id, role.config.model) == (
        RoleSourceEnum.GLOBAL,
        "lpm_qwen",
        "qwen/qwen3-32b",
    )


@pytest.mark.parametrize(
    ("pick", "keys", "reason"),
    [
        ("lpm_grok", {"groq": KeyStatusEnum.READY}, RoleFallbackEnum.NO_KEY),
        (
            "lpm_grok",
            {"groq": KeyStatusEnum.READY, "xai": KeyStatusEnum.INVALID},
            RoleFallbackEnum.KEY_INVALID,
        ),
    ],
)
def test_a_pick_without_a_usable_key_falls_to_the_default_with_the_reason(
    pick: str, keys: dict[str, KeyStatusEnum], reason: RoleFallbackEnum
) -> None:
    role = _resolve(
        LLMRoleConfig(provider="groq", model="openai/gpt-oss-120b"), pick=pick, keys=keys
    )
    assert (role.source, role.model_id, role.fallback_reason) == (
        RoleSourceEnum.GLOBAL,
        "lpm_gpt",
        reason,
    )
    assert role.picked_model_id == pick


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (ModelStatusEnum.RETIRED, RoleFallbackEnum.MODEL_RETIRED),
        (ModelStatusEnum.FAILED, RoleFallbackEnum.MODEL_NOT_READY),
        (ModelStatusEnum.NEEDS_CHECK, RoleFallbackEnum.MODEL_NOT_READY),
    ],
)
def test_a_stale_pick_falls_back_with_its_reason(
    status: ModelStatusEnum, reason: RoleFallbackEnum
) -> None:
    stale = replace(GROK, status=status)
    role = _resolve(pick=stale.id, catalog=ModelCatalog.of([stale, LOCAL_ROW]))
    assert (role.source, role.config, role.fallback_reason) == (
        RoleSourceEnum.GLOBAL,
        LOCAL,
        reason,
    )


def test_a_pick_of_a_model_that_no_longer_exists_counts_as_no_pick() -> None:
    role = _resolve(pick="lpm_gone")
    assert (role.source, role.fallback_reason, role.picked_model_id) == (
        RoleSourceEnum.GLOBAL,
        None,
        "lpm_gone",
    )


@pytest.mark.parametrize(
    ("default", "keys", "catalog", "reason"),
    [
        (LLMRoleConfig("xai", "grok-4.7"), {}, CATALOG, RoleFallbackEnum.NO_KEY),
        (
            LLMRoleConfig("xai", "grok-4.7"),
            {"xai": KeyStatusEnum.INVALID},
            CATALOG,
            RoleFallbackEnum.KEY_INVALID,
        ),
        (
            LLMRoleConfig("xai", LATEST_MODEL),
            KEYS,
            ModelCatalog.of([LOCAL_ROW]),
            RoleFallbackEnum.NO_READY_MODEL,
        ),
        (
            LLMRoleConfig("groq", "openai/gpt-oss-120b"),
            KEYS,
            ModelCatalog.of([replace(GPT, status=ModelStatusEnum.RETIRED)]),
            RoleFallbackEnum.MODEL_RETIRED,
        ),
        (
            LLMRoleConfig("groq", "not/listed"),
            KEYS,
            CATALOG,
            RoleFallbackEnum.MODEL_NOT_READY,
        ),
    ],
)
def test_an_unusable_global_default_falls_to_the_local_model_with_the_reason(
    default: LLMRoleConfig,
    keys: dict[str, KeyStatusEnum],
    catalog: ModelCatalog,
    reason: RoleFallbackEnum,
) -> None:
    role = _resolve(default, keys=keys, catalog=catalog)
    assert role.source is RoleSourceEnum.FALLBACK
    assert (role.config.provider, role.config.model) == ("local", "qwen3:8b")
    assert role.fallback_reason is reason


def test_the_first_failing_link_is_the_reason_reported() -> None:
    # The pick has no key, and the default "latest" has no ready model:
    # the pick's reason is reported.
    role = _resolve(
        LLMRoleConfig("groq", LATEST_MODEL),
        pick="lpm_grok",
        keys={"groq": KeyStatusEnum.READY},
        catalog=ModelCatalog.of([GROK, LOCAL_ROW]),
    )
    assert (role.source, role.fallback_reason) == (RoleSourceEnum.FALLBACK, RoleFallbackEnum.NO_KEY)
