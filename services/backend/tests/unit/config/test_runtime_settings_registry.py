"""
The runtime settings registry (config/runtime_settings.py): types and
ranges, cross-key rules, precedence (database over env over default),
RUNTIME_SETTINGS_LOCKED, and secret masking.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from config import AppSettings, LLMSettings, Settings
from config.features import FeatureSettings
from config.runtime_settings import (
    REGISTRY,
    mask,
    resolve,
    spec_for,
    to_runtime_config,
    validate_combination,
)
from core.enums import EnvironmentEnum
from core.exceptions.settings import SettingNotFoundError, SettingValidationError
from core.runtime_config import RuntimeConfig


def _settings(*, llm: dict | None = None, features: dict | None = None) -> Settings:
    return Settings(
        app=AppSettings(ENVIRONMENT=EnvironmentEnum.TESTING),
        llm=LLMSettings(**{"PLANNER_FAILOVER_PROVIDER": "groq", **(llm or {})}),
        features=FeatureSettings(
            **{
                "RAG_ENABLED": True,
                "ROUTING_LLM_PROVIDER": "default",
                "LOCAL_ROUTING_FALLBACK_TO_REMOTE": False,
                **(features or {}),
            }
        ),
    )


def test_unknown_keys_are_rejected() -> None:
    with pytest.raises(SettingNotFoundError):
        spec_for("rag.enable")


@pytest.mark.parametrize(
    ("key", "value", "expected"),
    [
        ("rag.enabled", False, False),
        ("rag.min_rerank_score", 0.25, 0.25),
        ("rag.rerank_max_candidates", 12, 12),
        ("rag.rerank_max_candidates", 12.0, 12),
        ("routing.provider", "local", "local"),
        ("llm.local.base_url", "http://ollama:11434", "http://ollama:11434"),
        ("llm.local.base_url", None, None),
        ("llm.local.keep_alive", "45m", "45m"),
        ("planner.timeout_s", 120, 120.0),
        ("turn.deadline_s", 90, 90.0),
        ("turn.answer_reserve_s", 0, 0.0),
    ],
)
def test_valid_values_are_coerced(key: str, value: object, expected: object) -> None:
    assert spec_for(key).validate(value) == expected


@pytest.mark.parametrize(
    ("key", "value", "reason"),
    [
        ("rag.enabled", "false", "true or false"),
        ("rag.min_rerank_score", 1.5, "at most 1"),
        ("rag.min_rerank_score", True, "must be a number"),
        ("rag.rerank_max_candidates", 0, "at least 1"),
        ("rag.rerank_max_candidates", 2.5, "whole number"),
        ("routing.provider", "groq", "one of default, local"),
        ("llm.local.base_url", "ollama:11434", r"http\(s\) URL"),
        ("llm.local.base_url", "ftp://x", r"http\(s\) URL"),
        ("llm.local.model", "", "non-empty"),
        ("llm.local.model", None, "must not be empty"),
        ("llm.local.keep_alive", "forever", "duration"),
        ("llm.local.num_ctx", 1024, "at least 2048"),
        ("planner.timeout_s", 0, "at least 1"),
        ("turn.deadline_s", 5, "at least 10"),
        ("turn.deadline_s", 301, "at most 300"),
        ("turn.answer_reserve_s", -1, "at least 0"),
        ("llm.local.model", "x" * 3000, "longer than"),
    ],
)
def test_invalid_values_are_rejected_with_the_key(key: str, value: object, reason: str) -> None:
    with pytest.raises(SettingValidationError, match=reason) as raised:
        spec_for(key).validate(value)

    assert raised.value.key == key
    assert raised.value.status_code == 422


def _values(**overrides: object) -> dict:
    values = {
        key: setting.value
        for key, setting in resolve(settings=_settings(), db_values={}, locked=frozenset()).items()
    }
    values["llm.local.base_url"] = "http://ollama:11434"
    values.update({key.replace("__", "."): value for key, value in overrides.items()})
    return values


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"routing.local_fallback_to_remote": True}, "only valid with routing.provider=local"),
        ({"routing.provider": "local", "llm.local.base_url": None}, "needs llm.local.base_url"),
        ({"routing.provider": "local", "llm.local.model": ""}, "needs llm.local.model"),
        (
            {"turn.deadline_s": 20.0, "turn.answer_reserve_s": 20.0},
            "must be less than turn.deadline_s",
        ),
    ],
)
def test_cross_key_rules(overrides: dict, message: str) -> None:
    values = _values()
    values.update(overrides)

    with pytest.raises(SettingValidationError, match=message):
        validate_combination(values, settings=_settings())


def test_fallback_needs_a_failover_provider() -> None:
    values = _values()
    values.update({"routing.provider": "local", "routing.local_fallback_to_remote": True})

    validate_combination(values, settings=_settings())
    with pytest.raises(SettingValidationError, match="PLANNER_FAILOVER_PROVIDER"):
        validate_combination(values, settings=_settings(llm={"PLANNER_FAILOVER_PROVIDER": ""}))


def test_rag_off_needs_general_knowledge_answers() -> None:
    values = _values()
    values["rag.enabled"] = False

    validate_combination(values, settings=_settings())
    with pytest.raises(SettingValidationError, match="ALLOW_GENERAL_KNOWLEDGE"):
        validate_combination(values, settings=_settings(llm={"ALLOW_GENERAL_KNOWLEDGE": False}))


def test_precedence_db_over_env_over_default() -> None:
    settings = _settings(llm={"PLANNER_TIMEOUT_S": 45.0})

    resolved = resolve(
        settings=settings,
        db_values={"rag.enabled": False},
        locked=frozenset(),
    )

    assert (resolved["rag.enabled"].value, resolved["rag.enabled"].source) == (False, "db")
    assert (resolved["planner.timeout_s"].value, resolved["planner.timeout_s"].source) == (
        45.0,
        "env",
    )
    assert resolved["llm.local.num_ctx"].source == "default"
    assert resolved["rag.enabled"].bootstrap_value is True


def test_a_locked_key_ignores_the_database() -> None:
    resolved = resolve(
        settings=_settings(), db_values={"rag.enabled": False}, locked=frozenset({"rag.enabled"})
    )

    assert resolved["rag.enabled"].value is True
    # Set explicitly in _settings(), so it counts as the env value.
    assert resolved["rag.enabled"].source == "env"
    assert resolved["rag.enabled"].locked is True


def test_a_stored_value_that_no_longer_validates_falls_back() -> None:
    resolved = resolve(
        settings=_settings(), db_values={"routing.provider": "groq"}, locked=frozenset()
    )

    assert resolved["routing.provider"].value == "default"
    assert resolved["routing.provider"].source == "env"


def test_with_an_empty_table_the_config_is_todays_behaviour() -> None:
    values = {
        key: s.value
        for key, s in resolve(settings=_settings(), db_values={}, locked=frozenset()).items()
    }

    config = to_runtime_config(values)

    assert config.rag_enabled is True
    assert config.routing_provider == "default"
    assert config.routing_local_fallback_to_remote is False
    assert config == replace(
        RuntimeConfig(),
        local_base_url=config.local_base_url,
        local_model=config.local_model,
        local_keep_alive=config.local_keep_alive,
        planner_timeout_s=config.planner_timeout_s,
    )


def test_secrets_are_masked_and_plain_values_are_not() -> None:
    secret = replace(spec_for("llm.local.model"), is_secret=True)

    assert mask(secret, "qwen3:8b") == "********"
    assert mask(secret, None) is None
    assert mask(spec_for("llm.local.model"), "qwen3:8b") == "qwen3:8b"


def test_every_key_maps_to_the_runtime_config_or_is_restart_only() -> None:
    for spec in REGISTRY.values():
        assert spec.config_attr or spec.requires_restart, spec.key
        if spec.config_attr:
            assert hasattr(RuntimeConfig(), spec.config_attr), spec.key


def test_the_turn_defaults_are_a_60_s_turn_with_a_15_s_answer_reserve() -> None:
    resolved = resolve(settings=_settings(), db_values={}, locked=frozenset())

    assert resolved["turn.deadline_s"].value == 60.0
    assert resolved["turn.answer_reserve_s"].value == 15.0
    assert RuntimeConfig().turn_deadline_s == 60.0
    assert RuntimeConfig().turn_answer_reserve_s == 15.0
