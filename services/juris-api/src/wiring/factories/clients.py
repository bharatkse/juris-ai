"""
Runtime client composition.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import TYPE_CHECKING

from adapters.clients.mcp.registry import MCPServerRegistry
from adapters.clients.resolver import LLMResolver
from adapters.credentials.encrypted_store import EncryptedCredentialStore
from adapters.observability.error_text import error_text
from adapters.observability.logger import get_logger
from agentic.agents.prompts.token_budget import count_tokens
from core.llm_models import LOCAL_PROVIDER
from core.runtime_config import RuntimeConfig, current_runtime_config
from wiring.containers import ClientContainer
from wiring.factories.cache import build_cache
from wiring.factories.llm_resolver import build_credential_store, build_llm_resolver
from wiring.factories.mcp import build_mcp_registry
from wiring.factories.search import build_content_fetcher, build_searxng_client
from wiring.rag_runtime import LazyHybridRetriever, RagRuntime, SwitchableEmbeddingProvider

if TYPE_CHECKING:
    from config.settings import Settings
    from wiring.mcp_gateway import McpGateway

log = get_logger(__name__)


def create_clients(
    *,
    settings: Settings,
    runtime_config: RuntimeConfig | None = None,
    credentials: EncryptedCredentialStore | None = None,
    mcp_gateway: McpGateway | None = None,
) -> ClientContainer:
    """
    ``runtime_config``: the effective runtime settings at startup
    (RuntimeSettingsService), which decide whether the RAG models are
    loaded now. Omitted: core.runtime_config's current values.

    ``credentials``: the provider API key store main.py built and checked
    at startup (build_credential_store()). Omitted: one is built.

    ``mcp_gateway``: the MCP servers called through it; None while it is off.
    """

    config = runtime_config or current_runtime_config()
    credential_store = credentials or build_credential_store(settings=settings)
    llm_resolver: LLMResolver = build_llm_resolver(settings=settings, credentials=credential_store)
    mcp_registry: MCPServerRegistry = build_mcp_registry(settings=settings, mcp_gateway=mcp_gateway)
    # Built once, shared by build_rag_pipeline() (embedding memoization)
    # and build_faithfulness_backend() (judge memoization, wired in
    # factories/executor.py) -- see wiring/factories/cache.py.
    cache = build_cache(settings=settings)

    # The RAG guard point (rag.enabled, wiring/rag_runtime.py). RAG on at
    # startup with RAG_PRELOAD (the defaults): the embedding and reranker
    # models load here, once, as before runtime settings. RAG off: nothing
    # is loaded until rag.enabled is switched on.
    rag_runtime = RagRuntime(settings=settings, cache=cache)
    if config.rag_enabled and settings.features.RAG_PRELOAD:
        rag_runtime.build_at_startup()

    return ClientContainer(
        llm_resolver=llm_resolver,
        mcp_registry=mcp_registry,
        searxng_client=build_searxng_client(settings=settings),
        content_fetcher=build_content_fetcher(settings=settings),
        hybrid_retriever=LazyHybridRetriever(rag_runtime),
        embedding_provider=SwitchableEmbeddingProvider(rag_runtime),
        cache=cache,
        rag_runtime=rag_runtime,
        credential_store=credential_store,
    )


async def close_clients(clients: ClientContainer) -> None:
    """
    Close the process-lifetime HTTP clients at application shutdown
    (main.py's lifespan): the LLM resolver (review R17; the judges share
    it, so this closes theirs too), the SearXNG client and the content
    fetcher. Each is closed on its own: one failing to close is logged
    and doesn't keep the others open.
    """

    closers = (
        ("llm_resolver", clients.llm_resolver.aclose),
        ("searxng_client", clients.searxng_client.close),
        ("content_fetcher", clients.content_fetcher.close),
    )

    for name, close in closers:
        try:
            await close()
        except Exception as exc:
            log.warning(
                "Failed to close client at shutdown.",
                extra={"client": name, "error": error_text(exc)},
            )


def local_role_models(config: RuntimeConfig) -> tuple[str, ...]:
    """
    The local models the LLM roles name, routing first (the planner runs
    before the answer), without repeats; empty when no role is local.
    """

    models: list[str] = []
    for role in (config.llm_routing, config.llm_query):
        if role.provider == LOCAL_PROVIDER and role.model not in models:
            models.append(role.model)
    return tuple(models)


async def warm_up_local_llm(clients: ClientContainer, config: RuntimeConfig) -> None:
    """
    Load the local models the LLM roles name (llm.routing's first), so
    the first requests don't wait for a cold load (~80 s on a CPU host,
    longer than PLANNER_TIMEOUT_S; review R18). Not llm.local.model: a role
    may name another local model. Logs how long each took; a failure
    (Ollama down) is logged and never raised (the planner fails over, if
    configured to).
    """

    models = local_role_models(config)
    if not models:
        log.info(
            "Local LLM warm-up skipped: no LLM role uses the local provider.",
            extra={"operation": "warm_up_local_llm"},
        )
        return

    local = clients.llm_resolver.get(LOCAL_PROVIDER)
    for model in models:
        started = time.monotonic()
        try:
            await local.warm_up(model=model)
        except Exception as exc:
            log.warning(
                "Local LLM warm-up failed.",
                extra={
                    "operation": "warm_up_local_llm",
                    "model": model,
                    "error_type": type(exc).__name__,
                    "duration_seconds": round(time.monotonic() - started, 1),
                },
            )
            continue
        log.info(
            "Local LLM warmed up.",
            extra={
                "operation": "warm_up_local_llm",
                "model": model,
                "duration_seconds": round(time.monotonic() - started, 1),
            },
        )


class LocalModelWarmer:
    """
    Runs warm_up_local_llm() in the background at startup and again when
    a settings change names different local role models
    (RuntimeSettingsService.on_change), so a role switched to a local
    model is loaded before its first turn. One warm-up at a time: a newer
    change cancels the one in flight.
    """

    def __init__(self, clients: ClientContainer) -> None:
        self._clients = clients
        self._task: asyncio.Task[None] | None = None

    def start(self, config: RuntimeConfig) -> None:
        if self._task is not None:
            self._task.cancel()
        self._task = asyncio.create_task(warm_up_local_llm(self._clients, config))

    def on_settings_change(self, old: RuntimeConfig, new: RuntimeConfig) -> None:
        if local_role_models(new) and local_role_models(new) != local_role_models(old):
            self.start(new)

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None


async def warm_up_token_counter() -> None:
    """
    Load the token counter's encoding (tiktoken cl100k_base) in a worker
    thread at startup. The first token-quota check otherwise loads it on
    the event loop inside a chat turn, downloading it when the image
    carries no copy (TIKTOKEN_CACHE_DIR; the API image ships one). A
    failure is logged, never raised: the first count then retries it.
    """

    started = time.monotonic()

    try:
        await asyncio.to_thread(count_tokens, "warm up")
    except Exception as exc:
        log.warning(
            "Token counter warm-up failed.",
            extra={
                "operation": "warm_up_token_counter",
                "error_type": type(exc).__name__,
                "duration_seconds": round(time.monotonic() - started, 1),
            },
        )
        return

    log.info(
        "Token counter warmed up.",
        extra={
            "operation": "warm_up_token_counter",
            "duration_seconds": round(time.monotonic() - started, 1),
        },
    )
