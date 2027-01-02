"""
Application entry point for the Juris-AI API.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from redis.asyncio import Redis
from redis.exceptions import RedisError

from adapters.observability.logger import get_logger, setup_logging
from adapters.observability.telemetry import configure_telemetry, shutdown_telemetry
from adapters.persistence.llm_model_catalog import ModelCatalogCache
from adapters.persistence.sqlalchemy.repositories.llm_provider_model import LLM_MODELS_CHANNEL
from adapters.persistence.sqlalchemy.repositories.llm_provider_setting import (
    LLM_CREDENTIALS_CHANNEL,
)
from adapters.persistence.sqlalchemy.session import engine, session_factory
from adapters.persistence.token_usage_recorder import TokenUsageRecorder
from api.exception_handlers import register_exception_handlers
from api.middleware.request_context import RequestContextMiddleware
from api.openapi import build_openapi
from api.utilities.api_response import ApiResponse
from api.v1.routers import api_router
from application.services.agent_runs import AgentRunTracker
from application.services.agent_state_cleanup import AgentStateCleaner
from application.services.conversation_deletion import (
    CONVERSATION_DELETED_CHANNEL,
    ConversationDeletions,
)
from application.services.user_roles import UserRoleService
from config.base import env_value
from config.settings import get_settings
from core.constants import API_DESCRIPTION, API_TITLE
from core.enums import CacheBackendEnum
from core.runtime_config import RuntimeConfig
from core.token_usage import install_token_usage_sink
from core.utils.file_system import ensure_dir
from wiring.composition import create_ai_orchestrator
from wiring.factories.access_policy import create_rbac, get_policy_engine
from wiring.factories.agent_state import (
    create_agent_state_cleanup,
    create_conversation_purge,
)
from wiring.factories.clients import (
    LocalModelWarmer,
    close_clients,
    create_clients,
    warm_up_token_counter,
)
from wiring.factories.guardrails import create_input_guardrail_service
from wiring.factories.llm_models import build_llm_model_objects
from wiring.factories.llm_resolver import (
    ResolverModelChecker,
    build_credential_store,
    build_transport_key,
    hosted_providers_in_use,
)
from wiring.factories.mcp import build_send_routes
from wiring.factories.user_memory import (
    create_memory_content_guard,
    create_memory_extraction_scheduler,
)
from wiring.llm_turn_config import UserTurnConfig
from wiring.mcp_gateway import build_mcp_gateway
from wiring.runtime_settings import RuntimeSettingsService, listen_dsn_for

logger = get_logger(__name__)

settings = get_settings()

REDIS_CHECK_TIMEOUT_SECONDS = 5

# Direct message servers, which no longer exist.
IGNORED_SETTINGS = ("MCP_GMAIL_SERVER_URL", "MCP_SLACK_SERVER_URL", "MCP_DIRECT_SEND_ORIGINS")

# How long shutdown waits for in-flight memory extraction runs before
# cancelling them. Cancelling is safe (see MemoryExtractionScheduler).
MEMORY_EXTRACTION_SHUTDOWN_TIMEOUT_SECONDS = 10.0


def initialize_logging() -> None:
    """
    Configure application logging.
    """

    setup_logging(
        level=settings.logging.LOG_LEVEL,
        fmt=settings.logging.LOG_FORMAT,
        log_file=settings.logging.LOG_FILE,
        max_mb=settings.logging.LOG_MAX_MB,
        backup_count=settings.logging.LOG_BACKUP_COUNT,
    )


def initialize_storage() -> None:
    """
    Ensure required application directories exist.
    """

    for directory in (
        settings.logging.PROCESS_DATA_DIRECTORY,
        settings.logging.LOG_DIRECTORY,
    ):
        ensure_dir(directory)


def initialize_observability() -> None:
    """
    Configure application observability.
    """

    configure_telemetry()


async def check_redis() -> None:
    """
    Verify the configured Redis is reachable before serving traffic.

    Regression guard for REDIS_HOST/REDIS_PORT resolving to the wrong
    place -- a hardcoded "localhost" inside the api container is the
    container itself, not the redis service, and nothing surfaced it
    until the first request touched the cache. Not optional under
    CACHE_BACKEND=REDIS: the LLM-judge and embedding memoization call
    the cache with no fallback, so an unreachable Redis fails every
    guardrail-reviewed request. Fail fast at startup instead. Skipped
    for the in-memory backend, which never connects to Redis.
    """

    if settings.security.CACHE_BACKEND is not CacheBackendEnum.REDIS:
        return

    host = settings.security.REDIS_HOST
    port = settings.security.REDIS_PORT

    # Same URL wiring/factories/cache.py connects with, so this
    # exercises exactly the connection the cache will use.
    client = Redis.from_url(
        settings.security.REDIS_URL,
        socket_connect_timeout=REDIS_CHECK_TIMEOUT_SECONDS,
        socket_timeout=REDIS_CHECK_TIMEOUT_SECONDS,
    )

    try:
        await client.ping()

    except (RedisError, OSError) as exc:
        raise RuntimeError(
            f"Redis is unreachable at {host}:{port} "
            "(check REDIS_HOST/REDIS_PORT -- inside a container 'localhost' "
            "is the container itself, not the redis service)."
        ) from exc

    finally:
        await client.aclose()

    logger.info(
        "Redis connection verified.",
        extra={
            "operation": "check_redis",
            "host": host,
            "port": port,
        },
    )


def log_deprecated_settings() -> None:
    """
    Warn once per deprecated token quota variable that is set (renamed in
    #84): its new name, and the value in effect. A new name set as well
    wins over the old one.
    """

    rate_limit = settings.rate_limit

    for deprecated in rate_limit.deprecated_names():
        value = getattr(rate_limit, deprecated.new_name)

        if deprecated.new_name_also_set:
            message = (
                f"{deprecated.old_name} and {deprecated.new_name} are both set; "
                f"{deprecated.new_name} ({value}) is used. Remove the deprecated "
                f"{deprecated.old_name}."
            )
        else:
            message = (
                f"{deprecated.old_name} is deprecated; rename it to "
                f"{deprecated.new_name} (value in effect: {value})."
            )

        logger.warning(
            message,
            extra={
                "operation": "startup",
                "deprecated_setting": deprecated.old_name,
                "replacement": deprecated.new_name,
                "value_in_effect": value,
                "new_name_also_set": deprecated.new_name_also_set,
            },
        )


def warn_of_ignored_settings() -> None:
    """
    Name the settings for direct message servers that are still set: nothing
    reads them, and whoever set them expects messages to go out. Names only,
    since an address may hold a secret.
    """

    names = [name for name in IGNORED_SETTINGS if env_value(name)]
    if names:
        logger.warning(
            f"Ignored, remove from the environment: {', '.join(names)}. Messages go out "
            "only through the MCP gateway (MCP_GATEWAY_ROUTES).",
            extra={"operation": "startup", "ignored_settings": names},
        )


async def warn_without_active_admin() -> None:
    """
    Global settings, provider keys and quotas can be changed only by an admin.
    Without one the API runs, and they stay as they are.
    """

    async with session_factory() as session:
        admins = await UserRoleService(
            session=session, roles=get_policy_engine().policy.roles
        ).active_admins()

    if not admins:
        logger.warning(
            "There is no active admin: global settings, provider keys and quotas are "
            "locked. Create one with: make admin-create-first EMAIL=<a registered user>",
            extra={"operation": "startup"},
        )


def log_feature_configuration(config: RuntimeConfig) -> None:
    """
    Log the runtime configuration in effect at startup (system_settings
    over env over defaults, config/runtime_settings.py). Later changes are
    logged by RuntimeSettingsService when they apply.
    """

    logger.info(
        "Feature configuration: rag_enabled=%s routing_provider=%s "
        "local_routing_fallback_to_remote=%s.",
        config.rag_enabled,
        config.routing_provider,
        config.routing_local_fallback_to_remote,
        extra={
            "operation": "startup",
            "rag_enabled": config.rag_enabled,
            "routing_provider": config.routing_provider,
            "local_routing_fallback_to_remote": config.routing_local_fallback_to_remote,
            "local_model": config.local_model,
            "local_base_url": config.local_base_url,
        },
    )


async def startup() -> None:
    """
    Perform application startup tasks.
    """

    initialize_logging()

    logger.info(
        "Application starting.",
        extra={
            "application": settings.app.APP_NAME,
            "version": settings.app.APP_VERSION,
            "environment": settings.app.ENVIRONMENT,
        },
    )

    log_deprecated_settings()
    warn_of_ignored_settings()

    initialize_storage()
    initialize_observability()
    await check_redis()

    logger.info(
        "Application started successfully.",
    )


async def shutdown() -> None:
    """
    Perform application shutdown tasks.
    """

    logger.info(
        "Application shutting down.",
    )


@asynccontextmanager
async def lifespan(
    app: FastAPI,
):
    """
    Manage application lifecycle and runtime resources.
    """

    await startup()

    try:
        await warn_without_active_admin()

        async with AsyncPostgresSaver.from_conn_string(
            settings.langgraph_database_url,
        ) as checkpointer:
            await checkpointer.setup()

            # Runtime settings (system_settings over env over defaults)
            # first: they decide whether the RAG models load now.
            runtime_settings = RuntimeSettingsService(
                settings=settings,
                session_factory=session_factory,
                ttl_seconds=settings.features.RUNTIME_SETTINGS_TTL_S,
                listen_dsn=listen_dsn_for(settings),
            )
            # Provider API keys (llm_provider_settings: the shared stored key,
            # then env). Its cached sealed rows are dropped when a write is notified.
            credential_store = build_credential_store(settings=settings)
            runtime_settings.on_notify(LLM_CREDENTIALS_CHANNEL, credential_store.invalidate)
            # The global model list (llm_provider_models), cached per process
            # and dropped when any worker changes it.
            model_catalog = ModelCatalogCache(session_factory=session_factory)
            runtime_settings.on_notify(LLM_MODELS_CHANNEL, model_catalog.invalidate)
            # Which conversation each run belongs to, stopping the runs of a
            # deleted one in every process, and deleting their saved state.
            run_tracker = AgentRunTracker(session_factory=session_factory)
            conversation_purge = create_conversation_purge()
            app.state.conversation_purge = conversation_purge
            agent_state_cleaner = AgentStateCleaner(
                cleanup=create_agent_state_cleanup(), purge=conversation_purge
            )
            run_tracker.on_stopped = agent_state_cleaner.wake
            conversation_deletions = ConversationDeletions(
                session_factory=session_factory,
                runs=run_tracker,
                wake_cleanup=agent_state_cleaner.wake,
            )
            app.state.conversation_deletions = conversation_deletions
            runtime_settings.on_notify(
                CONVERSATION_DELETED_CHANNEL, conversation_deletions.on_notify
            )
            await runtime_settings.start()
            app.state.runtime_settings = runtime_settings
            log_feature_configuration(runtime_settings.current())
            # Never refuses to start on a key: warns once per stored key that
            # can't be opened (re-enter it) and per provider in use with none.
            await credential_store.check_startup(
                expected_providers=hosted_providers_in_use(settings, runtime_settings.current()),
            )

            # MCP servers called through the gateway (None while it is off).
            # A gateway that is down doesn't stop the start: its servers stay
            # unavailable until it confirms them. Before create_clients(),
            # and read by the JWKS and health routes.
            mcp_gateway = build_mcp_gateway(settings=settings, access=create_rbac())
            app.state.mcp_gateway = mcp_gateway
            if mcp_gateway is not None:
                await mcp_gateway.start()

            # Built once and shared: the orchestrator and user memory
            # must use the same process-lifetime embedding model, not
            # two loaded copies (see wiring/factories/rag.py).
            clients = create_clients(
                settings=settings,
                runtime_config=runtime_settings.current(),
                credentials=credential_store,
                mcp_gateway=mcp_gateway,
            )
            app.state.send_routes = build_send_routes(mcp_gateway=mcp_gateway)
            # Provider keys and user models: the store keys are written
            # through, the P-256 key the browser encrypts a key to (derived
            # from JWT_SECRET_KEY), and the model checker (also key tests).
            app.state.credential_store = credential_store
            app.state.credential_transport = build_transport_key(settings=settings)
            app.state.model_checker = ResolverModelChecker(
                resolver=clients.llm_resolver,
                settings=settings,
            )
            # The global model list, the users' role picks (cached in Redis)
            # and the resolver a turn and the settings APIs share (pick,
            # global default, local default); the sync keeps the list in
            # step with each provider's, one runner per provider across
            # workers.
            llm_models = build_llm_model_objects(
                settings=settings,
                engine=engine,
                session_factory=session_factory,
                catalog=model_catalog,
                keys=credential_store,
                cache=clients.cache,
                lister=app.state.model_checker,
                checker=app.state.model_checker,
            )
            app.state.user_role_resolver = llm_models.resolver
            app.state.user_role_picks = llm_models.picks
            app.state.llm_model_sync = llm_models.sync
            runtime_settings.on_change(clients.rag_runtime.on_settings_change)
            app.state.rag_runtime = clients.rag_runtime

            # Each LLM call's token usage (llm_call_token_usage) and the
            # quota counters, written in the background; installed before
            # any LLM call is made (the warm-ups below).
            token_usage_recorder = TokenUsageRecorder(
                session_factory=session_factory,
                timezone=settings.rate_limit.quota_timezone,
            )
            install_token_usage_sink(token_usage_recorder.record)
            token_usage_recorder.start()

            # Before the background tasks below: it waits for the database, and
            # they would run ahead of the rest of startup meanwhile.
            await agent_state_cleaner.start()

            # Each provider's model list, then its unchecked models (also
            # those a worker that stopped mid-check left), in the background
            # with no user: after the usage sink, so the checks are recorded.
            llm_models.sync.start_all()

            # In the background: startup doesn't wait for a model load
            # (~80 s cold on a CPU host), and a failure only logs. The
            # local models the LLM roles name; again when a role changes.
            local_model_warmer = LocalModelWarmer(clients)
            local_model_warmer.start(runtime_settings.current())
            runtime_settings.on_change(local_model_warmer.on_settings_change)
            # Same for the RAG models' weights (built, not loaded, by
            # create_clients()): a no-op when RAG is off at startup.
            rag_warm_up = asyncio.create_task(clients.rag_runtime.warm_up())
            token_counter_warm_up = asyncio.create_task(warm_up_token_counter())

            app.state.embedding_provider = clients.embedding_provider

            # Screens each chat message for prompt attacks (review S6);
            # None when INPUT_GUARD_ENABLED is off.
            app.state.input_guardrail = create_input_guardrail_service(
                settings=settings,
                llm_resolver=clients.llm_resolver,
            )

            app.state.ai_orchestrator = create_ai_orchestrator(
                checkpointer=checkpointer,
                run_tracker=run_tracker,
                clients=clients,
                # The global snapshot with the user's own LLM roles merged in.
                runtime_config=UserTurnConfig(
                    runtime=runtime_settings,
                    resolver=llm_models.resolver,
                    picks=llm_models.picks,
                    session_factory=session_factory,
                ),
            )

            logger.info(
                "AI orchestrator initialized.",
            )

            # Built once, here, and read from app.state by the chat and
            # HITL-resume dependencies -- never per request (it owns the
            # set of in-flight background runs).
            # One content guard for extraction and the memory routes.
            memory_content_guard = create_memory_content_guard(settings=settings)

            app.state.memory_content_guard = memory_content_guard

            memory_extraction_scheduler = create_memory_extraction_scheduler(
                settings=settings,
                clients=clients,
                guard=memory_content_guard,
            )

            app.state.memory_extraction_scheduler = memory_extraction_scheduler

            try:
                yield

            finally:
                await agent_state_cleaner.stop()
                await memory_extraction_scheduler.shutdown(
                    timeout_seconds=MEMORY_EXTRACTION_SHUTDOWN_TIMEOUT_SECONDS,
                )
                if mcp_gateway is not None:
                    await mcp_gateway.stop()
                await local_model_warmer.stop()
                await llm_models.sync.aclose()
                for warm_up in (rag_warm_up, token_counter_warm_up):
                    warm_up.cancel()
                    with suppress(asyncio.CancelledError):
                        await warm_up
                # After the extraction runs that may still use them.
                await close_clients(clients)
                # Every LLM call has ended: write what is still queued.
                install_token_usage_sink(None)
                await token_usage_recorder.stop()
                await runtime_settings.stop()

    finally:
        await shutdown()
        shutdown_telemetry()


def configure_middleware(
    app: FastAPI,
) -> None:
    """
    Register application middleware.
    """

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.app.CORS_ORIGINS,
        allow_credentials=settings.app.CORS_ALLOW_CREDENTIALS,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.add_middleware(
        RequestContextMiddleware,
    )


def configure_routes(
    app: FastAPI,
) -> None:
    """
    Register API routes.
    """

    app.include_router(
        api_router,
    )

    @app.get(
        "/",
        include_in_schema=False,
    )
    async def root() -> ApiResponse:
        """
        Root endpoint.
        """

        return ApiResponse(
            success=True,
            data={
                "name": settings.app.APP_NAME,
                "version": settings.app.APP_VERSION,
                "environment": settings.app.ENVIRONMENT,
                "docs": ("/docs" if settings.app.ENABLE_DOCS else None),
                "health": "/api/v1/health",
            },
        )


def configure_instrumentation(
    app: FastAPI,
) -> None:
    """
    Configure framework-level OpenTelemetry instrumentation.
    """

    if not settings.app.OTEL_TRACING:
        return

    FastAPIInstrumentor.instrument_app(
        app,
    )


def _operation_id(route: APIRoute) -> str:
    return route.name


def create_app() -> FastAPI:
    """
    Create and configure the FastAPI application.
    """

    app = FastAPI(
        title=API_TITLE,
        description=API_DESCRIPTION,
        version=settings.app.APP_VERSION,
        docs_url=("/docs" if settings.app.ENABLE_DOCS else None),
        redoc_url=("/redoc" if settings.app.ENABLE_DOCS else None),
        openapi_url=("/openapi.json" if settings.app.ENABLE_DOCS else None),
        lifespan=lifespan,
        # operationId = the route function's name (unique across the API),
        # instead of FastAPI's path-derived default; it names the generated
        # web client types.
        generate_unique_id_function=_operation_id,
    )

    configure_middleware(
        app,
    )

    configure_instrumentation(
        app,
    )

    register_exception_handlers(
        app,
    )

    configure_routes(
        app,
    )

    # Required/optional in response schemas as sent on the wire (api/openapi.py).
    app.openapi = lambda: build_openapi(app)  # type: ignore[method-assign]

    return app


app = create_app()


if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host=settings.app.HOST,
        port=settings.app.PORT,
        reload=settings.app.DEBUG,
        workers=(1 if settings.app.DEBUG else settings.app.WORKERS),
        log_level=settings.logging.LOG_LEVEL.lower(),
    )
