"""
The composition root under the runtime settings (core.runtime_config):
each guard reads the turn's config, so flipping a setting changes the
next turn without rebuilding anything.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import main
from adapters.clients.llm.local import LocalLLMClient, LocalLLMOptions
from agentic.orchestration.timing import RuntimeMode, TurnTimer
from config import AppSettings, LLMSettings, Settings
from config.features import FeatureSettings
from core.enums import EnvironmentEnum, LLMProviderEnum
from core.exceptions.rag import RagDisabledError, RagUnavailableError
from core.llm_roles import LLMRoleConfig, LLMRoleEnum
from core.runtime_config import RuntimeConfig, runtime_config_scope
from wiring.containers import RegistryContainer
from wiring.factories import clients as clients_factory
from wiring.factories import planner as planner_factory
from wiring.factories.llm_resolver import local_llm_options
from wiring.factories.registries import create_registries
from wiring.factories.tools import register_tools
from wiring.rag_runtime import LazyHybridRetriever, RagRuntime, SwitchableEmbeddingProvider

RAG_ON = RuntimeConfig()
RAG_OFF = RuntimeConfig(rag_enabled=False)


def _settings(**features: object) -> Settings:
    return Settings(
        app=AppSettings(ENVIRONMENT=EnvironmentEnum.TESTING),
        llm=LLMSettings(PLANNER_FAILOVER_PROVIDER="groq"),
        features=FeatureSettings(
            **{
                "RAG_ENABLED": True,
                "ROUTING_LLM_PROVIDER": "default",
                "LOCAL_ROUTING_FALLBACK_TO_REMOTE": False,
                "RAG_PRELOAD": True,
                **features,
            }
        ),
    )


# --- RAG: models at startup ---------------------------------------------------


def _create_clients(settings: Settings, config: RuntimeConfig):
    with (
        patch.object(clients_factory, "build_llm_resolver"),
        patch.object(clients_factory, "build_mcp_registry"),
        patch.object(clients_factory, "build_cache"),
        patch.object(clients_factory, "build_searxng_client"),
        patch.object(clients_factory, "build_content_fetcher"),
        patch("wiring.rag_runtime.build_rag_pipeline") as build,
    ):
        return clients_factory.create_clients(settings=settings, runtime_config=config), build


def test_rag_on_at_startup_loads_the_models_as_before() -> None:
    clients, build = _create_clients(_settings(), RAG_ON)

    build.assert_called_once()
    assert clients.rag_runtime.pipeline is build.return_value
    assert clients.rag_runtime.status(RAG_ON) == "enabled"


def test_rag_off_at_startup_loads_nothing() -> None:
    clients, build = _create_clients(_settings(), RAG_OFF)

    build.assert_not_called()
    assert clients.rag_runtime.pipeline is None
    assert clients.rag_runtime.status(RAG_OFF) == "disabled"


def test_rag_on_without_preload_loads_on_first_use() -> None:
    clients, build = _create_clients(_settings(RAG_PRELOAD=False), RAG_ON)

    build.assert_not_called()
    assert clients.rag_runtime.status(RAG_ON) == "initializing"


@pytest.mark.asyncio
async def test_warm_up_loads_the_built_models_in_a_worker_thread() -> None:
    """
    Building the pipeline only constructs the models; before warm_up() the
    first chat turn after a recreate loaded (or downloaded) them itself.
    """

    import threading

    pipeline = MagicMock()
    threads: list[threading.Thread] = []
    pipeline.warm_up.side_effect = lambda: threads.append(threading.current_thread())
    with patch("wiring.rag_runtime.build_rag_pipeline", return_value=pipeline):
        runtime = RagRuntime(settings=_settings(), cache=MagicMock())
        runtime.build_at_startup()
        await runtime.warm_up()

    pipeline.warm_up.assert_called_once_with()
    assert threads[0] is not threading.main_thread()


@pytest.mark.asyncio
async def test_warm_up_is_a_no_op_until_the_pipeline_is_built() -> None:
    with patch("wiring.rag_runtime.build_rag_pipeline") as build:
        runtime = RagRuntime(settings=_settings(), cache=MagicMock())
        await runtime.warm_up()

    build.assert_not_called()


@pytest.mark.asyncio
async def test_a_failed_warm_up_is_retried_then_only_logged() -> None:
    pipeline = MagicMock()
    pipeline.warm_up.side_effect = OSError("no network")
    settings = _settings(RAG_WARM_UP_ATTEMPTS=3, RAG_WARM_UP_RETRY_S=0)
    with patch("wiring.rag_runtime.build_rag_pipeline", return_value=pipeline):
        runtime = RagRuntime(settings=settings, cache=MagicMock())
        runtime.build_at_startup()
        await runtime.warm_up()

    assert pipeline.warm_up.call_count == 3
    assert runtime.status(RAG_ON) == "enabled"


@pytest.mark.asyncio
async def test_a_warm_up_that_fails_at_boot_succeeds_on_a_retry() -> None:
    """
    2026-12-08: the container restarted as the host resumed, before DNS
    worked; one failed attempt left the models to load in the first turn.
    """

    pipeline = MagicMock()
    pipeline.warm_up.side_effect = [OSError("Temporary failure in name resolution"), None]
    settings = _settings(RAG_WARM_UP_ATTEMPTS=3, RAG_WARM_UP_RETRY_S=0)
    with patch("wiring.rag_runtime.build_rag_pipeline", return_value=pipeline):
        runtime = RagRuntime(settings=settings, cache=MagicMock())
        runtime.build_at_startup()
        await runtime.warm_up()

    assert pipeline.warm_up.call_count == 2


# --- RAG: hot switch ----------------------------------------------------------


def _runtime(build: MagicMock) -> RagRuntime:
    runtime = RagRuntime(settings=_settings(), cache=MagicMock())
    return runtime


@pytest.mark.asyncio
async def test_switching_rag_on_builds_once_off_the_loop_and_reports_ready() -> None:
    pipeline = MagicMock()
    pipeline.hybrid_retriever.retrieve = AsyncMock(return_value=["hit"])
    with patch("wiring.rag_runtime.build_rag_pipeline", return_value=pipeline) as build:
        runtime = RagRuntime(settings=_settings(), cache=MagicMock())
        retriever = LazyHybridRetriever(runtime)
        with runtime_config_scope(RAG_ON):
            results = await asyncio.gather(
                retriever.retrieve(query="a", top_k=1), retriever.retrieve(query="b", top_k=1)
            )

    build.assert_called_once()
    assert results == [["hit"], ["hit"]]
    assert runtime.status(RAG_ON) == "enabled"


@pytest.mark.asyncio
async def test_a_failed_model_load_is_rag_unavailable_and_the_flag_stays_on() -> None:
    with patch("wiring.rag_runtime.build_rag_pipeline", side_effect=OSError("no model")):
        runtime = RagRuntime(settings=_settings(), cache=MagicMock())
        with runtime_config_scope(RAG_ON), pytest.raises(RagUnavailableError) as raised:
            await LazyHybridRetriever(runtime).retrieve(query="a", top_k=1)

    assert raised.value.status_code == 503
    assert raised.value.error_code == "RAG_UNAVAILABLE"
    assert runtime.status(RAG_ON) == "unavailable"


@pytest.mark.asyncio
async def test_with_rag_off_retrieval_and_embeddings_refuse_without_building() -> None:
    with patch("wiring.rag_runtime.build_rag_pipeline") as build:
        runtime = RagRuntime(settings=_settings(), cache=MagicMock())
        with runtime_config_scope(RAG_OFF):
            with pytest.raises(RagDisabledError) as raised:
                await SwitchableEmbeddingProvider(runtime).embed(texts=["x"])
            with pytest.raises(RagDisabledError):
                await LazyHybridRetriever(runtime).retrieve(query="x", top_k=1)

    build.assert_not_called()
    assert raised.value.status_code == 409
    assert raised.value.error_code == "RAG_DISABLED"


@pytest.mark.asyncio
async def test_switching_rag_on_starts_the_build_in_the_background() -> None:
    pipeline = MagicMock()
    with patch("wiring.rag_runtime.build_rag_pipeline", return_value=pipeline) as build:
        runtime = RagRuntime(settings=_settings(), cache=MagicMock())
        await runtime.on_settings_change(RAG_OFF, RAG_ON)
        await runtime._background  # type: ignore[misc]

    build.assert_called_once()
    # The weights too, not only the objects (rag.preload).
    pipeline.warm_up.assert_called_once_with()
    assert runtime.status(RAG_ON) == "enabled"


@pytest.mark.parametrize(("config", "visible"), [(RAG_ON, True), (RAG_OFF, False)])
def test_the_retriever_is_visible_only_while_rag_is_on(
    config: RuntimeConfig, visible: bool
) -> None:
    registries: RegistryContainer = create_registries()
    clients = MagicMock()
    register_tools(clients=clients, registries=registries, approval_service=MagicMock())
    registry = registries.tool_registry

    with runtime_config_scope(config):
        names = [spec.name for spec in registry.describe(names=["retriever", "web_research"])]
        exists = registry.exists(key="retriever")

    assert ("retriever" in names) is visible
    assert "web_research" in names
    assert exists is visible


# --- Routing ------------------------------------------------------------------


def _planner():
    clients = MagicMock()
    clients.llm_resolver.get.side_effect = lambda provider: f"client:{provider.value}"
    with patch.object(planner_factory, "get_settings", return_value=_settings()):
        return planner_factory.create_planner(clients=clients, registries=MagicMock())._llm_planner


@pytest.mark.parametrize(
    ("config", "local_only", "use_fallback", "budget_model"),
    [
        (RuntimeConfig(), False, True, None),
        (
            RuntimeConfig(routing_provider="local", local_base_url="http://o:11434"),
            True,
            False,
            "qwen3:8b",
        ),
        (
            RuntimeConfig(
                routing_provider="local",
                routing_local_fallback_to_remote=True,
                local_base_url="http://o:11434",
            ),
            False,
            True,
            "qwen3:8b",
        ),
        (
            # llm.routing is the failover's own client: nothing to fail
            # over to.
            RuntimeConfig(
                llm_routing=LLMRoleConfig(provider="groq", model="openai/gpt-oss-120b"),
            ),
            False,
            False,
            None,
        ),
        (
            RuntimeConfig(
                routing_provider="local",
                local_base_url="http://o:11434",
                llm_routing=LLMRoleConfig(provider="local", model="qwen3:4b"),
            ),
            True,
            False,
            "qwen3:4b",
        ),
    ],
    ids=[
        "default",
        "local_only",
        "local_with_fallback",
        "routing_role_is_the_failover",
        "budget_follows_the_routing_model",
    ],
)
def test_the_planner_reads_its_routing_per_request(
    config: RuntimeConfig, local_only: bool, use_fallback: bool, budget_model: str | None
) -> None:
    planner = _planner()

    with runtime_config_scope(config):
        routing = planner._routing()

    assert planner._llm.role is LLMRoleEnum.ROUTING
    assert planner._fallback_llm == f"client:{LLMProviderEnum.GROQ.value}"
    assert (routing.local_only, routing.use_fallback, routing.budget_model) == (
        local_only,
        use_fallback,
        budget_model,
    )
    # No explicit planner.timeout_s: the routing role's provider's bound.
    expected = {"local": 120.0, "groq": 30.0}[config.llm_routing.provider]
    assert routing.timeout_seconds == expected


def test_an_explicit_planner_timeout_replaces_the_local_provider_s_only() -> None:
    planner = _planner()
    hosted = LLMRoleConfig(provider="groq", model="openai/gpt-oss-120b")

    with runtime_config_scope(RuntimeConfig(planner_timeout_s=45.0)):
        local_routing = planner._routing()
    with runtime_config_scope(RuntimeConfig(planner_timeout_s=45.0, llm_routing=hosted)):
        hosted_routing = planner._routing()

    assert local_routing.timeout_seconds == 45.0
    assert hosted_routing.timeout_seconds == 30.0


# --- Local LLM options ----------------------------------------------------------


@pytest.mark.asyncio
async def test_the_warm_up_loads_the_same_context_size_as_real_calls() -> None:
    options = LocalLLMOptions(
        base_url="http://o:11434", model="qwen3:8b", num_ctx=16384, keep_alive="10m"
    )
    client = LocalLLMClient(base_url=None, model="ignored", options=lambda: options)
    ollama = MagicMock()
    ollama.generate = AsyncMock()
    with patch("adapters.clients.llm.local.AsyncClient", return_value=ollama):
        await client.warm_up()

    kwargs = ollama.generate.await_args.kwargs
    assert kwargs["model"] == "qwen3:8b"
    assert kwargs["keep_alive"] == "10m"
    assert kwargs["options"] == client._request_options(options) == {"num_ctx": 16384}


def test_local_options_follow_the_runtime_config() -> None:
    config = RuntimeConfig(
        local_base_url="http://other:11434",
        local_model="qwen3:4b",
        local_timeout_s=20,
        local_num_ctx=8192,
        local_keep_alive="5m",
        local_think=True,
    )

    options = local_llm_options(config, connect_timeout_s=3.0)

    assert options == LocalLLMOptions(
        base_url="http://other:11434",
        model="qwen3:4b",
        timeout_s=20,
        connect_timeout_s=3.0,
        num_ctx=8192,
        keep_alive="5m",
        think=True,
    )


def test_a_new_base_url_gets_its_own_ollama_client() -> None:
    current = {"url": "http://a:11434"}
    client = LocalLLMClient(
        base_url=None,
        model="m",
        options=lambda: LocalLLMOptions(base_url=current["url"], model="m"),
    )

    first = client._client_for(client.options())
    current["url"] = "http://b:11434"
    second = client._client_for(client.options())

    assert first is not second
    assert client._client_for(client.options()) is second


# --- Observability --------------------------------------------------------------


def test_each_turn_reports_its_mode_on_the_log_line_and_span() -> None:
    span = MagicMock()
    timer = TurnTimer(RuntimeMode(routing_provider="local", rag_enabled=False))

    with patch("agentic.orchestration.timing.log") as log:
        timer.report(current_span=span, request_id="r1", outcome="completed")

    span.set_attribute.assert_any_call("turn.routing_provider", "local")
    span.set_attribute.assert_any_call("turn.rag_enabled", False)
    extra = log.info.call_args.kwargs["extra"]
    assert (extra["routing_provider"], extra["rag_enabled"]) == ("local", False)


def test_startup_logs_one_neutral_line_and_no_warnings() -> None:
    with patch.object(main, "logger") as logger:
        main.log_feature_configuration(RuntimeConfig(rag_enabled=False, routing_provider="local"))

    logger.info.assert_called_once()
    assert "rag_enabled=%s routing_provider=%s" in logger.info.call_args.args[0]
    assert logger.info.call_args.args[1:3] == (False, "local")
    logger.warning.assert_not_called()
