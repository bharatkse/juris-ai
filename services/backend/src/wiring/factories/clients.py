"""
Runtime client composition.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from adapters.clients.mcp.registry import MCPServerRegistry
from adapters.clients.resolver import LLMResolver
from adapters.observability.logger import get_logger
from agentic.agents.prompts.token_budget import count_tokens
from core.credentials import CredentialStore
from core.enums import LLMProviderEnum
from core.runtime_config import RuntimeConfig, current_runtime_config
from wiring.containers import ClientContainer
from wiring.factories.cache import build_cache
from wiring.factories.llm_resolver import build_llm_resolver
from wiring.factories.mcp import build_mcp_registry
from wiring.factories.search import build_content_fetcher, build_searxng_client
from wiring.rag_runtime import LazyHybridRetriever, RagRuntime, SwitchableEmbeddingProvider

if TYPE_CHECKING:
    from config.settings import Settings

log = get_logger(__name__)


def create_clients(
    *,
    settings: Settings,
    runtime_config: RuntimeConfig | None = None,
    credentials: CredentialStore | None = None,
) -> ClientContainer:
    """
    ``runtime_config``: the effective runtime settings at startup
    (RuntimeSettingsService), which decide whether the RAG models are
    loaded now. Omitted: core.runtime_config's current values.

    ``credentials``: the provider API key store main.py built and checked
    at startup (build_credential_store()). Omitted: one is built.
    """

    config = runtime_config or current_runtime_config()
    llm_resolver: LLMResolver = build_llm_resolver(settings=settings, credentials=credentials)
    mcp_registry: MCPServerRegistry = build_mcp_registry(settings=settings)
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
                extra={"client": name, "error": str(exc)},
            )


async def warm_up_local_llm(clients: ClientContainer) -> None:
    """
    Load the local model (llm.local.model), when an LLM role uses the local
    provider, so the first requests after startup don't wait for a cold
    load (~80 s on a CPU host, longer than PLANNER_TIMEOUT_S; review R18).
    A role on another local model (llm.routing.model) still loads cold on
    its first call. Run in the background by main.py's
    lifespan. Logs how long it took; a failure (Ollama down) is logged
    and never raised (the planner fails over, if configured to).
    """

    config = current_runtime_config()
    if LLMProviderEnum.LOCAL.value not in (config.llm_routing.provider, config.llm_query.provider):
        log.info(
            "Local LLM warm-up skipped: no LLM role uses the local provider.",
            extra={"operation": "warm_up_local_llm"},
        )
        return

    started = time.monotonic()

    try:
        await clients.llm_resolver.get(LLMProviderEnum.LOCAL).warm_up()
    except Exception as exc:
        log.warning(
            "Local LLM warm-up failed.",
            extra={
                "operation": "warm_up_local_llm",
                "error_type": type(exc).__name__,
                "duration_seconds": round(time.monotonic() - started, 1),
            },
        )
        return

    log.info(
        "Local LLM warmed up.",
        extra={
            "operation": "warm_up_local_llm",
            "duration_seconds": round(time.monotonic() - started, 1),
        },
    )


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
