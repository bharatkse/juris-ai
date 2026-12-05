"""
The composition root under the temporary debug switches (config/debug.py).

RAG_ENABLED=false: no embedding or reranker model is built, no
"retriever" tool is registered (so neither the planner nor an agent sees
its schema), embeddings raise RagDisabledError, and the executor runs
without a library or a coverage judge.

ROUTING_LLM_PROVIDER=local: the planner uses the local client only, with
a remote failover only when LOCAL_ROUTING_FALLBACK_TO_REMOTE is set.

With no flags set, every one of these is as before.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

import main
from agentic.orchestration.timing import RuntimeMode, TurnTimer
from agentic.registry.tool import ToolRegistry
from agentic.tools.library.parser import ParserTool
from config import AppSettings, LLMSettings, Settings
from config.debug import DebugModeSettings
from core.enums import EnvironmentEnum, LLMProviderEnum
from core.exceptions.rag import RagDisabledError
from rag.disabled import DisabledEmbeddingProvider
from wiring.containers import ClientContainer, RegistryContainer
from wiring.factories import clients as clients_factory
from wiring.factories import executor as executor_factory
from wiring.factories import planner as planner_factory
from wiring.factories.tools import register_tools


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
        llm=LLMSettings(PLANNER_FAILOVER_PROVIDER="groq"),
        debug=_debug(**debug),
    )


def _create_clients(settings: Settings) -> tuple[ClientContainer, MagicMock]:
    with (
        patch.object(clients_factory, "build_llm_resolver"),
        patch.object(clients_factory, "build_mcp_registry"),
        patch.object(clients_factory, "build_cache"),
        patch.object(clients_factory, "build_searxng_client"),
        patch.object(clients_factory, "build_content_fetcher"),
        patch.object(clients_factory, "build_rag_pipeline") as build_rag_pipeline,
    ):
        return clients_factory.create_clients(settings=settings), build_rag_pipeline


# --- RAG_ENABLED -------------------------------------------------------------


def test_with_rag_on_the_pipeline_is_built_as_before() -> None:
    clients, build_rag_pipeline = _create_clients(_settings())

    build_rag_pipeline.assert_called_once()
    assert clients.hybrid_retriever is build_rag_pipeline.return_value.hybrid_retriever
    assert clients.embedding_provider is build_rag_pipeline.return_value.embedding_provider


def test_with_rag_off_no_model_is_built() -> None:
    with (
        patch("wiring.factories.rag.SentenceTransformerEmbeddingProvider") as embeddings,
        patch("wiring.factories.rag.CrossEncoderReranker") as reranker,
    ):
        clients, build_rag_pipeline = _create_clients(_settings(RAG_ENABLED=False))

    build_rag_pipeline.assert_not_called()
    embeddings.assert_not_called()
    reranker.assert_not_called()
    assert clients.hybrid_retriever is None
    assert isinstance(clients.embedding_provider, DisabledEmbeddingProvider)


@pytest.mark.asyncio
async def test_the_disabled_embedding_provider_refuses_with_a_typed_503() -> None:
    provider = DisabledEmbeddingProvider()

    with pytest.raises(RagDisabledError) as raised:
        await provider.embed(texts=["article 21"])
    with pytest.raises(RagDisabledError):
        await provider.embed_one(text="article 21")

    assert raised.value.status_code == 503
    assert raised.value.error_code == "RAG_DISABLED"
    assert raised.value.expose_message is True
    assert raised.value.message == "Document search is temporarily disabled."


def _registered_tools(hybrid_retriever: object | None) -> ToolRegistry:
    clients = MagicMock()
    clients.hybrid_retriever = hybrid_retriever
    tool_registry = ToolRegistry()
    register_tools(
        clients=clients,
        registries=RegistryContainer(agent_registry=MagicMock(), tool_registry=tool_registry),
        approval_service=MagicMock(),
    )
    return tool_registry


def test_with_rag_on_the_retriever_is_registered() -> None:
    registry = _registered_tools(hybrid_retriever=MagicMock())

    assert [spec.name for spec in registry.describe(names=["retriever"])] == ["retriever"]


def test_with_rag_off_no_prompt_sees_the_retriever() -> None:
    registry = _registered_tools(hybrid_retriever=None)

    # describe() builds both the planner's and every agent's tool list.
    names = [spec.name for spec in registry.describe(names=["retriever", "web_research"])]
    assert names == ["web_research"]


@pytest.mark.parametrize("rag_enabled", [True, False])
def test_the_executor_has_a_library_only_with_rag_on(rag_enabled: bool) -> None:
    clients = MagicMock()
    clients.hybrid_retriever = MagicMock() if rag_enabled else None

    registries = MagicMock()
    registries.tool_registry.resolve.return_value = ParserTool()

    with (
        patch.object(executor_factory, "ExecutionGraphFactory") as graph_factory,
        patch.object(executor_factory, "Executor"),
    ):
        executor_factory.create_executor(
            registries=registries,
            clients=clients,
            settings=_settings(RAG_ENABLED=rag_enabled),
            collaboration_bus=MagicMock(),
            checkpointer=MagicMock(),
            compliance_log=MagicMock(),
        )

    kwargs = graph_factory.call_args.kwargs
    assert kwargs["library_available"] is rag_enabled
    assert (kwargs["evidence_coverage_judge"] is not None) is rag_enabled


# --- ROUTING_LLM_PROVIDER ----------------------------------------------------


def _planner(settings: Settings):
    clients = MagicMock()
    clients.llm_resolver.get.side_effect = lambda provider: f"client:{provider.value}"
    with patch.object(planner_factory, "get_settings", return_value=settings):
        return planner_factory.create_planner(clients=clients, registries=MagicMock())._llm_planner


def test_default_routing_is_local_first_with_groq_failover_as_before() -> None:
    planner = _planner(_settings())

    assert planner._llm == f"client:{LLMProviderEnum.LOCAL.value}"
    assert planner._fallback_llm == f"client:{LLMProviderEnum.GROQ.value}"
    assert planner._local_only is False
    assert planner._prompt_builder._budget_model is None


def test_local_routing_uses_only_the_local_model() -> None:
    settings = _settings(ROUTING_LLM_PROVIDER="local")

    planner = _planner(settings)

    assert planner._llm == f"client:{LLMProviderEnum.LOCAL.value}"
    assert planner._fallback_llm is None
    assert planner._local_only is True
    assert planner._local_only_base_url == settings.llm.LLM_LOCAL_BASE_URL
    assert planner._prompt_builder._budget_model == settings.llm.LLM_LOCAL_MODEL


def test_local_routing_falls_back_only_when_allowed() -> None:
    planner = _planner(
        _settings(ROUTING_LLM_PROVIDER="local", LOCAL_ROUTING_FALLBACK_TO_REMOTE=True)
    )

    assert planner._fallback_llm == f"client:{LLMProviderEnum.GROQ.value}"
    assert planner._local_only is False


# --- Observability -----------------------------------------------------------


def test_each_turn_reports_the_mode_on_its_log_line_and_span() -> None:
    span = MagicMock()
    timer = TurnTimer(RuntimeMode(routing_provider="local", rag_enabled=False))

    with patch("agentic.orchestration.timing.log") as log:
        timer.report(current_span=span, request_id="r1", outcome="completed")

    span.set_attribute.assert_any_call("turn.routing_provider", "local")
    span.set_attribute.assert_any_call("turn.rag_enabled", False)
    extra = log.info.call_args.kwargs["extra"]
    assert extra["routing_provider"] == "local"
    assert extra["rag_enabled"] is False


def test_the_default_turn_mode_is_the_normal_one() -> None:
    assert RuntimeMode() == RuntimeMode(routing_provider="default", rag_enabled=True)


@pytest.mark.parametrize(
    ("debug", "warnings"),
    [
        ({}, []),
        ({"RAG_ENABLED": False}, ["TEMPORARY: RAG disabled"]),
        (
            {"RAG_ENABLED": False, "ROUTING_LLM_PROVIDER": "local"},
            ["TEMPORARY: RAG disabled", "TEMPORARY: routing on local LLM"],
        ),
    ],
)
def test_startup_logs_the_mode_and_warns_once_per_temporary_flag(
    debug: dict, warnings: list[str]
) -> None:
    with (
        patch.object(main, "settings", _settings(**debug)),
        patch.object(main, "logger") as logger,
    ):
        main.log_runtime_mode()

    logger.info.assert_called_once()
    assert [call.args[0] for call in logger.warning.call_args_list] == warnings
