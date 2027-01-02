"""
Unit tests for application entry point.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import iter_route_contexts
from redis.exceptions import ConnectionError as RedisConnectionError

import main
from api.middleware.request_context import RequestContextMiddleware
from application.services.memory_content_guard import MemoryContentGuard
from config.rate_limit import DeprecatedSetting
from core.enums import CacheBackendEnum
from core.runtime_config import RuntimeConfig
from wiring.llm_turn_config import UserTurnConfig


@patch("main.register_exception_handlers")
def test_create_app(
    mock_register_exception_handlers: MagicMock,
) -> None:
    """
    It should create and configure the FastAPI application.
    """

    app = main.create_app()

    assert isinstance(
        app,
        FastAPI,
    )

    assert app.title == main.API_TITLE
    assert app.description == main.API_DESCRIPTION
    assert app.version == main.settings.app.APP_VERSION

    mock_register_exception_handlers.assert_called_once_with(
        app,
    )


def test_create_app_registers_api_router() -> None:
    """
    It should include the API router.
    """

    app = main.create_app()

    paths = {route.path for route in iter_route_contexts(app.routes)}

    assert "/" in paths
    assert "/api/v1/health" in paths


def test_create_app_registers_cors_middleware() -> None:
    """
    It should register the CORS middleware.
    """

    app = main.create_app()

    middleware = {item.cls for item in app.user_middleware}

    assert CORSMiddleware in middleware


@pytest.mark.asyncio
async def test_a_disallowed_origin_gets_no_allow_origin_header() -> None:
    """
    It should not send Access-Control-Allow-Origin to an origin outside
    CORS_ORIGINS, and should echo an allowed one (S9).
    """

    app = main.create_app()
    allowed = main.settings.app.CORS_ORIGINS[0]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        denied = await client.get("/", headers={"Origin": "https://evil.example"})
        accepted = await client.get("/", headers={"Origin": allowed})

    assert "access-control-allow-origin" not in denied.headers
    assert accepted.headers["access-control-allow-origin"] == allowed


def test_create_app_registers_request_context_middleware() -> None:
    """
    It should register the request context middleware.
    """

    app = main.create_app()

    middleware = {item.cls for item in app.user_middleware}

    assert RequestContextMiddleware in middleware


@pytest.mark.asyncio
async def test_root_endpoint() -> None:
    """
    It should expose the root endpoint.
    """

    app = main.create_app()

    root = next(route.endpoint for route in iter_route_contexts(app.routes) if route.path == "/")

    response = await root()

    assert isinstance(
        response,
        main.ApiResponse,
    )

    assert response.status_code == 200

    # Handle body parsing whether bytes or string
    body_data = response.body.decode() if isinstance(response.body, bytes) else response.body
    payload = json.loads(body_data)

    assert payload["success"] is True

    assert payload["data"] == {
        "name": main.settings.app.APP_NAME,
        "version": main.settings.app.APP_VERSION,
        "environment": (
            main.settings.app.ENVIRONMENT.value
            if hasattr(main.settings.app.ENVIRONMENT, "value")
            else main.settings.app.ENVIRONMENT
        ),
        "docs": ("/docs" if main.settings.app.ENABLE_DOCS else None),
        "health": "/api/v1/health",
    }


@pytest.mark.asyncio
@patch("main.check_redis")
@patch("main.warn_without_active_admin")
@patch("main.create_memory_extraction_scheduler")
@patch("main.create_clients")
@patch("main.create_ai_orchestrator")
@patch("main.AsyncPostgresSaver.from_conn_string")
@patch("main.logger")
@patch("main.ensure_dir")
@patch("main.setup_logging")
async def test_lifespan(
    mock_setup_logging: MagicMock,
    mock_ensure_dir: MagicMock,
    mock_log: MagicMock,
    mock_from_conn_string: MagicMock,
    mock_create_ai_orchestrator: MagicMock,
    mock_create_clients: MagicMock,
    mock_create_memory_extraction_scheduler: MagicMock,
    mock_warn_without_active_admin: MagicMock,
    mock_check_redis: AsyncMock,
) -> None:
    """
    It should perform startup and shutdown tasks.
    """

    checkpointer = AsyncMock()

    @asynccontextmanager
    async def mock_checkpointer_context(
        connection_string: str,
    ):
        yield checkpointer

    mock_from_conn_string.side_effect = mock_checkpointer_context

    scheduler = MagicMock()
    scheduler.shutdown = AsyncMock()
    mock_create_memory_extraction_scheduler.return_value = scheduler

    clients = MagicMock()
    clients.llm_resolver.aclose = AsyncMock()
    clients.searxng_client.close = AsyncMock()
    clients.content_fetcher.close = AsyncMock()
    clients.rag_runtime.warm_up = AsyncMock()
    mock_create_clients.return_value = clients

    app = FastAPI()

    runtime_settings = MagicMock()
    runtime_settings.start = AsyncMock()
    runtime_settings.stop = AsyncMock()
    runtime_settings.snapshot = AsyncMock()
    runtime_settings.current.return_value = RuntimeConfig()

    credential_store = MagicMock()
    credential_store.check_startup = AsyncMock()

    with (
        patch.object(main, "LocalModelWarmer") as warmer_cls,
        patch.object(main, "TokenUsageRecorder") as recorder_cls,
        patch.object(main, "install_token_usage_sink") as install_sink,
        patch.object(main, "warm_up_token_counter", AsyncMock()) as token_warm_up,
        patch.object(main, "RuntimeSettingsService", return_value=runtime_settings) as settings_cls,
        patch.object(main, "log_feature_configuration") as log_features,
        patch.object(main, "build_credential_store", return_value=credential_store),
        patch.object(main, "ModelCatalogCache") as catalog_cls,
        patch.object(main, "build_llm_model_objects") as build_llm_models,
        patch.object(main, "AgentStateCleaner") as cleaner_cls,
    ):
        cleaner_cls.return_value.start = AsyncMock()
        cleaner_cls.return_value.stop = AsyncMock()
        build_llm_models.return_value.sync.aclose = AsyncMock()
        warmer_cls.return_value.stop = AsyncMock()
        recorder_cls.return_value.stop = AsyncMock()
        async with main.lifespan(app):
            # The scheduler is already on app.state DURING the yielded
            # lifetime, not only after -- built once here, not per request.
            assert app.state.memory_extraction_scheduler is scheduler
            clients.llm_resolver.aclose.assert_not_awaited()

    # The local models the LLM roles name are warmed up in the background,
    # from the shared clients, and again when a role changes.
    warmer = warmer_cls.return_value
    warmer_cls.assert_called_once_with(clients)
    warmer.start.assert_called_once_with(runtime_settings.current.return_value)
    runtime_settings.on_change.assert_any_call(warmer.on_settings_change)
    warmer.stop.assert_awaited_once()
    # Each call's token usage goes to the recorder from startup to
    # shutdown, which writes what is still queued.
    recorder = recorder_cls.return_value
    recorder_cls.assert_called_once_with(
        session_factory=main.session_factory, timezone=main.settings.rate_limit.quota_timezone
    )
    recorder.start.assert_called_once_with()
    recorder.stop.assert_awaited_once()
    assert [c.args for c in install_sink.call_args_list] == [(recorder.record,), (None,)]
    # Saved agent state of deleted conversations is cleaned up while it runs.
    cleaner_cls.return_value.start.assert_awaited_once_with()
    cleaner_cls.return_value.stop.assert_awaited_once_with()
    # So are the RAG models' weights (built, not loaded, by create_clients).
    clients.rag_runtime.warm_up.assert_called_once_with()
    # And the token counter's encoding (tiktoken), off the event loop.
    token_warm_up.assert_called_once_with()

    # The shared LLM clients (the judges' too) are closed on shutdown (R17).
    clients.llm_resolver.aclose.assert_awaited_once()

    mock_setup_logging.assert_called_once_with(
        level=main.settings.logging.LOG_LEVEL,
        fmt=main.settings.logging.LOG_FORMAT,
        log_file=main.settings.logging.LOG_FILE,
        max_mb=main.settings.logging.LOG_MAX_MB,
        backup_count=main.settings.logging.LOG_BACKUP_COUNT,
    )

    assert mock_ensure_dir.call_count == 2

    mock_ensure_dir.assert_any_call(
        main.settings.logging.PROCESS_DATA_DIRECTORY,
    )

    mock_ensure_dir.assert_any_call(
        main.settings.logging.LOG_DIRECTORY,
    )

    mock_check_redis.assert_awaited_once_with()

    mock_warn_without_active_admin.assert_awaited_once_with()

    checkpointer.setup.assert_awaited_once_with()

    # The orchestrator and user memory share one ClientContainer, so the
    # embedding model is loaded once.
    # Runtime settings load first and decide whether the RAG models load;
    # each turn takes its own snapshot.
    settings_cls.assert_called_once()
    runtime_settings.start.assert_awaited_once_with()
    log_features.assert_called_once_with(runtime_settings.current.return_value)
    mock_create_clients.assert_called_once_with(
        settings=main.settings,
        runtime_config=runtime_settings.current.return_value,
        credentials=credential_store,
        # The MCP gateway is off by default.
        mcp_gateway=None,
    )
    assert app.state.mcp_gateway is None
    # Provider API keys: the store's cache follows credential writes on
    # every worker, and a stored key that can't be opened is only a warning.
    # The model catalog too, on model-list changes. Both registered before
    # start(), which opens the LISTEN connection.
    model_catalog = catalog_cls.return_value
    assert [c.args for c in runtime_settings.on_notify.call_args_list] == [
        ("llm_credentials_changed", credential_store.invalidate),
        ("llm_models_changed", model_catalog.invalidate),
        ("conversation_deleted", app.state.conversation_deletions.on_notify),
    ]
    # The global model list: one runner per provider across workers, started
    # in the background at startup (also re-checking what a stopped worker
    # left unchecked), and stopped at shutdown.
    llm_models = build_llm_models.return_value
    build_llm_models.assert_called_once_with(
        settings=main.settings,
        engine=main.engine,
        session_factory=main.session_factory,
        catalog=model_catalog,
        keys=credential_store,
        cache=mock_create_clients.return_value.cache,
        lister=app.state.model_checker,
        checker=app.state.model_checker,
    )
    llm_models.sync.start_all.assert_called_once_with()
    llm_models.sync.aclose.assert_awaited_once_with()
    assert app.state.llm_model_sync is llm_models.sync
    assert app.state.user_role_picks is llm_models.picks
    credential_store.check_startup.assert_awaited_once_with(
        expected_providers=main.hosted_providers_in_use(
            main.settings, runtime_settings.current.return_value
        )
    )
    runtime_settings.on_change.assert_any_call(clients.rag_runtime.on_settings_change)
    assert app.state.runtime_settings is runtime_settings
    assert app.state.rag_runtime is clients.rag_runtime

    # Each turn's config: the global snapshot with the user's own LLM roles.
    orchestrator_kwargs = mock_create_ai_orchestrator.call_args.kwargs
    assert orchestrator_kwargs["checkpointer"] is checkpointer
    assert orchestrator_kwargs["clients"] is mock_create_clients.return_value
    turn_config = orchestrator_kwargs["runtime_config"]
    assert isinstance(turn_config, UserTurnConfig)
    assert turn_config._runtime is runtime_settings
    assert turn_config._resolver is app.state.user_role_resolver is llm_models.resolver
    assert turn_config._picks is llm_models.picks
    runtime_settings.stop.assert_awaited_once_with()

    assert app.state.ai_orchestrator is mock_create_ai_orchestrator.return_value
    assert app.state.embedding_provider is mock_create_clients.return_value.embedding_provider

    # One content guard, shared by extraction and the memory routes.
    assert isinstance(app.state.memory_content_guard, MemoryContentGuard)
    mock_create_memory_extraction_scheduler.assert_called_once_with(
        settings=main.settings,
        clients=mock_create_clients.return_value,
        guard=app.state.memory_content_guard,
    )

    # Shutdown waits for/cancels in-flight extraction runs -- confirmed
    # to run even though the lifespan block above exited normally.
    scheduler.shutdown.assert_awaited_once_with(
        timeout_seconds=main.MEMORY_EXTRACTION_SHUTDOWN_TIMEOUT_SECONDS,
    )

    # Starting, started, orchestrator initialized, shutting down (the
    # feature-configuration line is log_feature_configuration, patched).
    assert mock_log.info.call_count == 4

    mock_from_conn_string.assert_called_once_with(
        main.settings.langgraph_database_url,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("admins", [0, 1])
async def test_startup_warns_when_there_is_no_active_admin(admins: int) -> None:
    with (
        patch.object(main, "session_factory"),
        patch.object(main, "UserRoleService") as service,
        patch.object(main, "logger") as log,
    ):
        service.return_value.active_admins = AsyncMock(return_value=admins)
        await main.warn_without_active_admin()

    assert log.warning.call_count == (admins == 0)


@pytest.mark.asyncio
@patch("main.ensure_dir")
@patch("main.setup_logging")
async def test_lifespan_propagates_startup_errors(
    mock_setup_logging: MagicMock,
    mock_ensure_dir: MagicMock,
) -> None:
    """
    It should propagate startup failures.
    """

    mock_ensure_dir.side_effect = RuntimeError(
        "Startup failed",
    )

    app = FastAPI()

    with pytest.raises(
        RuntimeError,
        match="Startup failed",
    ):
        async with main.lifespan(
            app,
        ):
            pass

    mock_setup_logging.assert_called_once()


@pytest.mark.asyncio
@patch("main.logger")
@patch("main.Redis.from_url")
async def test_check_redis_pings_and_closes_client(
    mock_from_url: MagicMock,
    mock_log: MagicMock,
) -> None:
    """
    It should ping Redis at the resolved URL and always close the client.
    """

    client = AsyncMock()
    mock_from_url.return_value = client

    with patch.object(main.settings.security, "CACHE_BACKEND", CacheBackendEnum.REDIS):
        await main.check_redis()

    assert mock_from_url.call_args.args == (main.settings.security.REDIS_URL,)
    client.ping.assert_awaited_once_with()
    client.aclose.assert_awaited_once_with()
    mock_log.info.assert_called_once()


@pytest.mark.asyncio
@patch("main.Redis.from_url")
async def test_check_redis_raises_naming_host_and_port_when_unreachable(
    mock_from_url: MagicMock,
) -> None:
    """
    It should raise a RuntimeError naming the host and port, and still
    close the client, when Redis cannot be reached.
    """

    client = AsyncMock()
    client.ping.side_effect = RedisConnectionError("Connection refused")
    mock_from_url.return_value = client

    security = main.settings.security

    with (
        patch.object(security, "CACHE_BACKEND", CacheBackendEnum.REDIS),
        pytest.raises(RuntimeError, match=f"{security.REDIS_HOST}:{security.REDIS_PORT}"),
    ):
        await main.check_redis()

    client.aclose.assert_awaited_once_with()


@pytest.mark.asyncio
@patch("main.Redis.from_url")
async def test_check_redis_skipped_for_memory_backend(
    mock_from_url: MagicMock,
) -> None:
    """
    It should not connect to Redis when the in-memory cache backend is used.
    """

    with patch.object(main.settings.security, "CACHE_BACKEND", CacheBackendEnum.MEMORY):
        await main.check_redis()

    mock_from_url.assert_not_called()


def _settings_with(*deprecated: DeprecatedSetting) -> MagicMock:
    settings = MagicMock()
    settings.rate_limit.deprecated_names.return_value = deprecated
    settings.rate_limit.TOKEN_QUOTA_DAILY = 300_000
    settings.rate_limit.TOKEN_QUOTA_PER_REQUEST = 100_000
    return settings


@pytest.mark.parametrize("new_name_also_set", [False, True])
def test_a_deprecated_quota_name_is_logged_once_with_its_replacement(
    new_name_also_set: bool,
) -> None:
    deprecated = DeprecatedSetting(
        old_name="RATE_LIMIT_DAILY_TOKEN_QUOTA",
        new_name="TOKEN_QUOTA_DAILY",
        new_name_also_set=new_name_also_set,
    )

    with (
        patch.object(main, "settings", _settings_with(deprecated)),
        patch.object(main, "logger") as log,
    ):
        main.log_deprecated_settings()

    log.warning.assert_called_once()
    message = log.warning.call_args.args[0]
    extra = log.warning.call_args.kwargs["extra"]
    assert "RATE_LIMIT_DAILY_TOKEN_QUOTA" in message
    assert "TOKEN_QUOTA_DAILY" in message
    assert extra["value_in_effect"] == 300_000
    assert extra["new_name_also_set"] is new_name_also_set
    assert ("both set" in message) is new_name_also_set


def test_no_deprecated_names_logs_nothing() -> None:
    with (
        patch.object(main, "settings", _settings_with()),
        patch.object(main, "logger") as log,
    ):
        main.log_deprecated_settings()

    log.warning.assert_not_called()


@pytest.mark.parametrize("in_file", [False, True], ids=["environment", "env file"])
def test_settings_for_direct_servers_are_named_once_without_their_value(
    in_file: bool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    values = {
        "MCP_GMAIL_SERVER_URL": "http://user:secret-1@gmail.test/mcp",
        "MCP_DIRECT_SEND_ORIGINS": "http://secret-2.test",
    }
    env_file = tmp_path / ".env"
    env_file.write_text("".join(f"{k}={v}\n" for k, v in values.items()) if in_file else "")
    monkeypatch.setenv("SETTINGS_ENV_FILE", str(env_file))
    monkeypatch.setenv("MCP_SLACK_SERVER_URL", "")
    for name, value in values.items():
        monkeypatch.delenv(name, raising=False)
        if not in_file:
            monkeypatch.setenv(name, value)

    with patch.object(main, "logger") as log:
        main.warn_of_ignored_settings()

    log.warning.assert_called_once()
    logged = str(log.warning.call_args)
    assert log.warning.call_args.kwargs["extra"]["ignored_settings"] == list(values)
    assert all(name in log.warning.call_args.args[0] for name in values)
    assert "MCP_SLACK_SERVER_URL" not in logged
    assert "secret" not in logged


def test_without_settings_for_direct_servers_nothing_is_logged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SETTINGS_ENV_FILE", "")
    for name in main.IGNORED_SETTINGS:
        monkeypatch.delenv(name, raising=False)

    with patch.object(main, "logger") as log:
        main.warn_of_ignored_settings()

    log.warning.assert_not_called()
