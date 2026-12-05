"""
The temporary debug switches (config/debug.py): defaults are the normal
behaviour, and a combination that can't work fails when settings load.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from config import AppSettings, LLMSettings, Settings
from config.debug import DebugModeSettings
from core.enums import EnvironmentEnum


def _debug(**overrides: object) -> DebugModeSettings:
    # Explicit values, so the flags in the test process's environment
    # (make test-debug-mode) can't leak into these cases.
    return DebugModeSettings(
        **{
            "RAG_ENABLED": True,
            "ROUTING_LLM_PROVIDER": "default",
            "LOCAL_ROUTING_FALLBACK_TO_REMOTE": False,
            **overrides,
        }
    )


def _settings(**debug: object) -> Settings:
    return Settings(
        app=AppSettings(ENVIRONMENT=EnvironmentEnum.TESTING),
        debug=_debug(**debug),
    )


def test_the_defaults_are_the_normal_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("RAG_ENABLED", "ROUTING_LLM_PROVIDER", "LOCAL_ROUTING_FALLBACK_TO_REMOTE"):
        monkeypatch.delenv(name, raising=False)

    debug = DebugModeSettings(_env_file=None)

    assert debug.RAG_ENABLED is True
    assert debug.ROUTING_LLM_PROVIDER == "default"
    assert debug.LOCAL_ROUTING_FALLBACK_TO_REMOTE is False
    assert debug.local_routing is False
    assert debug.temporary_flags == ()


def test_flags_are_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.setenv("ROUTING_LLM_PROVIDER", "local")

    debug = DebugModeSettings(_env_file=None)

    assert debug.RAG_ENABLED is False
    assert debug.local_routing is True
    assert debug.temporary_flags == (
        "TEMPORARY: RAG disabled",
        "TEMPORARY: routing on local LLM",
    )


def test_an_unknown_routing_provider_fails() -> None:
    with pytest.raises(ValidationError):
        _debug(ROUTING_LLM_PROVIDER="groq")


def test_remote_fallback_without_local_routing_fails() -> None:
    with pytest.raises(ValidationError, match="only applies with ROUTING_LLM_PROVIDER=local"):
        _debug(LOCAL_ROUTING_FALLBACK_TO_REMOTE=True)


def test_remote_fallback_needs_a_failover_provider() -> None:
    with pytest.raises(ValidationError, match="needs PLANNER_FAILOVER_PROVIDER"):
        Settings(
            app=AppSettings(ENVIRONMENT=EnvironmentEnum.TESTING),
            llm=LLMSettings(PLANNER_FAILOVER_PROVIDER=""),
            debug=_debug(
                ROUTING_LLM_PROVIDER="local",
                LOCAL_ROUTING_FALLBACK_TO_REMOTE=True,
            ),
        )


def test_rag_disabled_needs_general_knowledge_answers() -> None:
    with pytest.raises(ValidationError, match="needs ALLOW_GENERAL_KNOWLEDGE=true"):
        Settings(
            app=AppSettings(ENVIRONMENT=EnvironmentEnum.TESTING),
            llm=LLMSettings(ALLOW_GENERAL_KNOWLEDGE=False),
            debug=_debug(RAG_ENABLED=False),
        )


def test_the_debug_profile_combination_is_valid() -> None:
    settings = _settings(RAG_ENABLED=False, ROUTING_LLM_PROVIDER="local")

    assert settings.debug.temporary_flags
