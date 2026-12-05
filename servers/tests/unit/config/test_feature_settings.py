"""
Bootstrap feature settings (config/features.py): the defaults are the
behaviour before the flags existed, and every combination of the flag
matrix either loads or fails fast with a clear error.
"""

from __future__ import annotations

import itertools

import pytest
from pydantic import ValidationError

from config import AppSettings, LLMSettings, Settings
from config.features import FeatureSettings
from core.enums import EnvironmentEnum

FLAG_ENV = (
    "RAG_ENABLED",
    "ROUTING_LLM_PROVIDER",
    "LOCAL_ROUTING_FALLBACK_TO_REMOTE",
    "RAG_PRELOAD",
    "RUNTIME_SETTINGS_LOCKED",
)


def _features(**overrides: object) -> FeatureSettings:
    # Explicit values, so the flags in the test process's environment
    # (the RAG_ENABLED=false CI job) can't leak into these cases.
    return FeatureSettings(
        **{
            "RAG_ENABLED": True,
            "ROUTING_LLM_PROVIDER": "default",
            "LOCAL_ROUTING_FALLBACK_TO_REMOTE": False,
            **overrides,
        }
    )


def test_the_defaults_preserve_the_existing_behaviour(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in FLAG_ENV:
        monkeypatch.delenv(name, raising=False)

    features = FeatureSettings(_env_file=None)

    assert features.RAG_ENABLED is True
    assert features.ROUTING_LLM_PROVIDER == "default"
    assert features.LOCAL_ROUTING_FALLBACK_TO_REMOTE is False
    assert features.RAG_PRELOAD is True
    assert features.locked_keys == frozenset()
    assert features.local_routing is False


def test_flags_are_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.setenv("ROUTING_LLM_PROVIDER", "local")
    monkeypatch.setenv("RUNTIME_SETTINGS_LOCKED", "rag.enabled, routing.provider")

    features = FeatureSettings(_env_file=None)

    assert features.RAG_ENABLED is False
    assert features.local_routing is True
    assert features.locked_keys == frozenset({"rag.enabled", "routing.provider"})


def test_an_unknown_routing_provider_fails() -> None:
    with pytest.raises(ValidationError):
        _features(ROUTING_LLM_PROVIDER="groq")


MATRIX = list(
    itertools.product(
        (True, False),  # RAG_ENABLED
        ("default", "local"),  # ROUTING_LLM_PROVIDER
        (False, True),  # LOCAL_ROUTING_FALLBACK_TO_REMOTE
        (True, False),  # ALLOW_GENERAL_KNOWLEDGE
        ("groq", ""),  # PLANNER_FAILOVER_PROVIDER
    )
)


def _expected_error(rag: bool, routing: str, fallback: bool, gk: bool, failover: str) -> str | None:
    if fallback and routing != "local":
        return "only applies with ROUTING_LLM_PROVIDER=local"
    if fallback and not failover:
        return "needs PLANNER_FAILOVER_PROVIDER"
    if not rag and not gk:
        return "needs ALLOW_GENERAL_KNOWLEDGE=true"
    return None


@pytest.mark.parametrize(("rag", "routing", "fallback", "gk", "failover"), MATRIX)
def test_every_flag_combination_loads_or_fails_fast(
    rag: bool, routing: str, fallback: bool, gk: bool, failover: str
) -> None:
    expected = _expected_error(rag, routing, fallback, gk, failover)

    def load() -> Settings:
        return Settings(
            app=AppSettings(ENVIRONMENT=EnvironmentEnum.TESTING),
            llm=LLMSettings(ALLOW_GENERAL_KNOWLEDGE=gk, PLANNER_FAILOVER_PROVIDER=failover),
            features=_features(
                RAG_ENABLED=rag,
                ROUTING_LLM_PROVIDER=routing,
                LOCAL_ROUTING_FALLBACK_TO_REMOTE=fallback,
            ),
        )

    if expected is None:
        settings = load()
        assert settings.features.RAG_ENABLED is rag
    else:
        with pytest.raises(ValidationError, match=expected):
            load()
