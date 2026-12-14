"""
The planner's clients: the local model, with the provider named by
PLANNER_FAILOVER_PROVIDER (Groq by default; empty turns failover off) as its
failover. The local model is warmed up in the background at startup.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.enums import LLMProviderEnum
from core.llm_roles import LLMRoleEnum
from wiring.factories import clients as clients_factory
from wiring.factories import planner as planner_factory
from wiring.factories.llm_resolver import RoleBoundLLMClient


def _clients() -> MagicMock:
    clients = MagicMock()
    clients.llm_resolver.get.side_effect = lambda provider: f"client:{provider.value}"
    return clients


@pytest.mark.parametrize(
    ("setting", "expected_fallback"),
    [("groq", "client:groq"), ("", None)],
)
def test_the_planner_fails_over_to_the_configured_provider(
    setting: str, expected_fallback: str | None
) -> None:
    settings = MagicMock()
    settings.llm.PLANNER_FAILOVER_PROVIDER = setting
    settings.llm.PLANNER_TIMEOUT_S = 45.0
    settings.llm.PLANNER_UNAVAILABLE_RETRY_AFTER_S = 12
    settings.agent_policy.PLAN_MAX_STEPS = 6

    with patch.object(planner_factory, "get_settings", return_value=settings):
        planner = planner_factory.create_planner(clients=_clients(), registries=MagicMock())

    llm_planner = planner._llm_planner
    # The primary is the llm.routing role, resolved per call.
    assert isinstance(llm_planner._llm, RoleBoundLLMClient)
    assert llm_planner._llm.role is LLMRoleEnum.ROUTING
    assert llm_planner._fallback_llm == expected_fallback
    assert llm_planner._unavailable_retry_after_seconds == 12


def test_the_planner_prompt_gets_the_history_limits_from_settings() -> None:
    settings = MagicMock()
    settings.llm.PLANNER_FAILOVER_PROVIDER = "groq"
    settings.llm.PLANNER_TIMEOUT_S = 8.0
    settings.llm.PLANNER_UNAVAILABLE_RETRY_AFTER_S = 30
    settings.llm.PLANNER_HISTORY_MAX_MESSAGES = 4
    settings.llm.PLANNER_HISTORY_ASSISTANT_CHARS = 300
    settings.agent_policy.PLAN_MAX_STEPS = 6

    with patch.object(planner_factory, "get_settings", return_value=settings):
        planner = planner_factory.create_planner(clients=_clients(), registries=MagicMock())

    builder = planner._llm_planner._prompt_builder
    assert builder._history_max_messages == 4
    assert builder._history_assistant_chars == 300


async def test_the_local_model_warm_up_logs_its_duration() -> None:
    local = MagicMock()
    local.warm_up = AsyncMock()
    clients = MagicMock()
    clients.llm_resolver.get.return_value = local

    with patch.object(clients_factory, "log") as log:
        await clients_factory.warm_up_local_llm(clients)

    clients.llm_resolver.get.assert_called_once_with(LLMProviderEnum.LOCAL)
    local.warm_up.assert_awaited_once()
    assert "duration_seconds" in log.info.call_args.kwargs["extra"]


async def test_a_failed_warm_up_is_logged_and_never_raised() -> None:
    local = MagicMock()
    local.warm_up = AsyncMock(side_effect=ConnectionError("ollama down"))
    clients = MagicMock()
    clients.llm_resolver.get.return_value = local

    with patch.object(clients_factory, "log") as log:
        await clients_factory.warm_up_local_llm(clients)

    log.warning.assert_called_once()


async def test_the_token_counter_is_loaded_in_a_worker_thread() -> None:
    """
    tiktoken's encoding loads (or downloads) on first use; at startup, off
    the event loop, not in the first chat turn's token-quota check.
    """

    import threading

    threads: list[threading.Thread] = []

    def count(text: str) -> int:
        threads.append(threading.current_thread())
        return 1

    with (
        patch.object(clients_factory, "count_tokens", side_effect=count),
        patch.object(clients_factory, "log") as log,
    ):
        await clients_factory.warm_up_token_counter()

    assert threads and threads[0] is not threading.main_thread()
    log.info.assert_called_once()


async def test_a_failed_token_counter_warm_up_is_logged_and_never_raised() -> None:
    with (
        patch.object(clients_factory, "count_tokens", side_effect=ConnectionError("no dns")),
        patch.object(clients_factory, "log") as log,
    ):
        await clients_factory.warm_up_token_counter()

    log.warning.assert_called_once()


async def test_the_warm_up_is_skipped_when_no_role_is_local() -> None:
    from core.llm_roles import LLMRoleConfig
    from core.runtime_config import RuntimeConfig, runtime_config_scope

    clients = MagicMock()
    hosted = RuntimeConfig(
        llm_routing=LLMRoleConfig(provider="groq", model="openai/gpt-oss-120b"),
        llm_query=LLMRoleConfig(provider="xai", model="grok-4.7"),
    )

    with runtime_config_scope(hosted), patch.object(clients_factory, "log") as log:
        await clients_factory.warm_up_local_llm(clients)

    clients.llm_resolver.get.assert_not_called()
    assert "skipped" in log.info.call_args.args[0]
