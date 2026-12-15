"""
Unit tests for the agents' LLM client (wiring/factories/agents.py).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from adapters.clients.llm.failover import FailoverLLMClient
from adapters.clients.llm.local import LocalLLMClient
from config.llm import LLMSettings
from config.settings import get_settings
from core.dto.clients.llm import LLMMessageDTO, LLMRequestDTO
from core.enums import LLMProviderEnum, MessageRoleEnum
from core.llm_roles import LLMRoleEnum
from wiring.factories.agents import build_agent_llm_client
from wiring.factories.llm_resolver import RoleBoundLLMClient, build_llm_resolver


def _build(*, failover: bool):
    settings = get_settings()
    resolver = build_llm_resolver(settings=settings)
    client = build_agent_llm_client(
        settings=SimpleNamespace(
            llm=SimpleNamespace(
                agent_local_failover=failover,
                LLM_LOCAL_FAILOVER_MIN_SECONDS=45.0,
                LLM_MODEL_CATALOG=settings.llm.LLM_MODEL_CATALOG,
            ),
        ),
        clients=SimpleNamespace(llm_resolver=resolver),
    )
    return client, resolver


def _request(words: int) -> LLMRequestDTO:
    return LLMRequestDTO(
        messages=(LLMMessageDTO(role=MessageRoleEnum.USER, content="word " * words),),
    )


def test_without_local_failover_agents_use_the_query_role() -> None:
    client, resolver = _build(failover=False)

    assert isinstance(client, RoleBoundLLMClient)
    assert client.role is LLMRoleEnum.QUERY
    # The default query role is Groq's default model: the static client.
    assert client._roles.get(LLMRoleEnum.QUERY) is resolver.get(LLMProviderEnum.GROQ)


def test_with_local_failover_agents_use_the_query_role_then_the_local_model() -> None:
    client, resolver = _build(failover=True)

    assert isinstance(client, FailoverLLMClient)
    assert isinstance(client._primary, RoleBoundLLMClient)
    assert client._primary.role is LLMRoleEnum.QUERY
    assert isinstance(client._fallback, LocalLLMClient)
    # Prompts are still budgeted for Groq.
    assert client.model == resolver.get(LLMProviderEnum.GROQ).model
    assert client._min_fallback_seconds == 45.0


def test_only_prompts_that_fit_the_local_window_are_failed_over() -> None:
    client, _ = _build(failover=True)

    assert client._fits_fallback(_request(1_000))
    # qwen3's window is 32,768 tokens; ~40k words can't fit.
    assert not client._fits_fallback(_request(40_000))


@pytest.mark.parametrize(
    ("value", "enabled"),
    [("ollama", True), ("local", True), ("none", False)],
)
def test_llm_local_decides_agent_failover(value: str, enabled: bool) -> None:
    llm = get_settings().llm.model_copy(update={"LLM_LOCAL": value})

    assert llm.agent_local_failover is enabled


def test_llm_local_defaults_to_no_failover_and_rejects_unknown_values() -> None:
    assert LLMSettings.model_fields["LLM_LOCAL"].default == "none"
    assert LLMSettings.model_fields["LLM_LOCAL_FAILOVER_MIN_SECONDS"].default == 60.0

    with pytest.raises(ValidationError):
        LLMSettings(LLM_LOCAL="groq", SEARXNG_BASE_URL="http://searxng:8080")


def test_startup_warns_about_a_catalog_model_with_no_budget(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from config.model_catalog import ModelCapabilities
    from wiring.factories.agents import install_token_budgets

    llm = LLMSettings(
        LLM_MODEL_CATALOG={
            "xai": {"grok-4.7": ModelCapabilities(supports_structured_output=True)},
            "groq": {"brand-new": ModelCapabilities(supports_structured_output=True)},
        }
    )

    with caplog.at_level("WARNING"):
        install_token_budgets(llm)

    warnings = [r for r in caplog.records if "no token budget" in r.getMessage()]
    assert [r.models for r in warnings] == [["groq/brand-new"]]


def test_the_default_catalog_needs_no_warning(caplog: pytest.LogCaptureFixture) -> None:
    from wiring.factories.agents import install_token_budgets

    with caplog.at_level("WARNING"):
        install_token_budgets(LLMSettings())

    assert not [r for r in caplog.records if "no token budget" in r.getMessage()]
