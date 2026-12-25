"""
The planner's clients: the local model, with the provider named by
PLANNER_FAILOVER_PROVIDER (Groq by default; empty turns failover off) as its
failover. The local model is warmed up in the background at startup.
"""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from config import LLMSettings
from core.enums import LLMProviderEnum
from core.llm_roles import LLMRoleConfig, LLMRoleEnum
from core.runtime_config import RuntimeConfig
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
        await clients_factory.warm_up_local_llm(clients, RuntimeConfig())

    clients.llm_resolver.get.assert_called_once_with(LLMProviderEnum.LOCAL)
    local.warm_up.assert_awaited_once_with(model="qwen3:8b")
    assert "duration_seconds" in log.info.call_args.kwargs["extra"]


async def test_a_failed_warm_up_is_logged_and_never_raised() -> None:
    local = MagicMock()
    local.warm_up = AsyncMock(side_effect=ConnectionError("ollama down"))
    clients = MagicMock()
    clients.llm_resolver.get.return_value = local

    with patch.object(clients_factory, "log") as log:
        await clients_factory.warm_up_local_llm(clients, RuntimeConfig())

    log.warning.assert_called_once()


async def test_the_models_warmed_are_the_ones_the_roles_name() -> None:
    """Not llm.local.model: llm.routing's local model first, then llm.query's."""

    local = MagicMock()
    local.warm_up = AsyncMock()
    clients = MagicMock()
    clients.llm_resolver.get.return_value = local
    config = RuntimeConfig(
        local_model="qwen3:8b",
        llm_routing=LLMRoleConfig(provider="local", model="qwen3:4b"),
        llm_query=LLMRoleConfig(provider="local", model="qwen3:8b"),
    )

    await clients_factory.warm_up_local_llm(clients, config)

    assert [c.kwargs["model"] for c in local.warm_up.await_args_list] == ["qwen3:4b", "qwen3:8b"]


async def test_the_warm_up_is_skipped_when_no_role_is_local() -> None:
    clients = MagicMock()
    hosted = RuntimeConfig(
        llm_routing=LLMRoleConfig(provider="groq", model="openai/gpt-oss-120b"),
        llm_query=LLMRoleConfig(provider="xai", model="grok-4.7"),
    )

    with patch.object(clients_factory, "log") as log:
        await clients_factory.warm_up_local_llm(clients, hosted)

    clients.llm_resolver.get.assert_not_called()
    assert "skipped" in log.info.call_args.args[0]


async def test_a_role_switched_to_another_local_model_is_warmed_again() -> None:
    import asyncio

    warmed: list[tuple[str, ...]] = []

    async def warm(_clients, config):
        warmed.append(clients_factory.local_role_models(config))

    groq = LLMRoleConfig(provider="groq", model="openai/gpt-oss-120b")
    # Both roles default to the local model: the query role is hosted here.
    hosted = RuntimeConfig(llm_routing=groq, llm_query=groq)
    local_4b = RuntimeConfig(
        llm_routing=LLMRoleConfig(provider="local", model="qwen3:4b"), llm_query=groq
    )

    with patch.object(clients_factory, "warm_up_local_llm", warm):
        warmer = clients_factory.LocalModelWarmer(MagicMock())
        warmer.on_settings_change(local_4b, local_4b)  # no change: nothing
        warmer.on_settings_change(hosted, hosted)  # no local role: nothing
        warmer.on_settings_change(hosted, local_4b)
        await asyncio.sleep(0)
        await warmer.stop()

    assert warmed == [("qwen3:4b",)]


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


# --- PLANNER_TIMEOUT_S at startup ------------------------------------------------


def _llm_settings(**values: object) -> MagicMock:
    settings = MagicMock()
    settings.llm = LLMSettings(**values)
    return settings


def test_an_env_planner_timeout_logs_a_startup_warning(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING, logger=planner_factory.__name__)

    assert planner_factory.warn_planner_timeout_override(_llm_settings(PLANNER_TIMEOUT_S=45.0))

    (record,) = (r for r in caplog.records if r.levelno == logging.WARNING)
    assert record.getMessage() == (
        "PLANNER_TIMEOUT_S=45 replaces the local provider's planner timeout (120 s); "
        "hosted providers keep their own (groq 30 s, xai 30 s, anthropic 30 s)."
    )
    assert record.operation == "planner_timeout_override"


@pytest.mark.parametrize("value", [None, 120.0])
def test_no_warning_when_it_overrides_nothing(
    value: float | None, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger=planner_factory.__name__)

    assert not planner_factory.warn_planner_timeout_override(_llm_settings(PLANNER_TIMEOUT_S=value))
    assert not [r for r in caplog.records if r.levelno == logging.WARNING]
