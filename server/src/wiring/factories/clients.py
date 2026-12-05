"""
Runtime client composition.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from adapters.clients.mcp.registry import MCPServerRegistry
from adapters.clients.resolver import LLMResolver
from adapters.observability.logger import get_logger
from core.enums import LLMProviderEnum
from rag.disabled import DisabledEmbeddingProvider
from wiring.containers import ClientContainer
from wiring.factories.cache import build_cache
from wiring.factories.llm_resolver import build_llm_resolver
from wiring.factories.mcp import build_mcp_registry
from wiring.factories.rag import build_rag_pipeline
from wiring.factories.search import build_content_fetcher, build_searxng_client

if TYPE_CHECKING:
    from config.settings import Settings
    from rag.hybrid_retriever import HybridRetriever
    from rag.protocols.embedding_provider import EmbeddingProviderProtocol

log = get_logger(__name__)


def create_clients(*, settings: Settings) -> ClientContainer:
    llm_resolver: LLMResolver = build_llm_resolver(settings=settings)
    mcp_registry: MCPServerRegistry = build_mcp_registry(settings=settings)
    # Built once, shared by build_rag_pipeline() (embedding memoization)
    # and build_faithfulness_backend() (judge memoization, wired in
    # factories/executor.py) -- see wiring/factories/cache.py.
    cache = build_cache(settings=settings)

    # The one RAG_ENABLED guard (config/debug.py): with RAG off, no
    # embedding or reranker model is loaded, hybrid_retriever is None
    # (so register_tools() registers no "retriever") and embeddings
    # raise RagDisabledError.
    hybrid_retriever: HybridRetriever | None = None
    embedding_provider: EmbeddingProviderProtocol = DisabledEmbeddingProvider()
    if settings.debug.RAG_ENABLED:
        rag_pipeline = build_rag_pipeline(settings=settings, cache=cache)
        hybrid_retriever = rag_pipeline.hybrid_retriever
        embedding_provider = rag_pipeline.embedding_provider

    return ClientContainer(
        llm_resolver=llm_resolver,
        mcp_registry=mcp_registry,
        searxng_client=build_searxng_client(settings=settings),
        content_fetcher=build_content_fetcher(settings=settings),
        # Loads the embedding + reranker models exactly once, here,
        # at process startup.
        hybrid_retriever=hybrid_retriever,
        embedding_provider=embedding_provider,
        cache=cache,
    )


async def close_clients(clients: ClientContainer) -> None:
    """
    Close the process-lifetime LLM clients at application shutdown
    (main.py's lifespan; review R17). The judges share this resolver, so
    this closes theirs too.
    """

    await clients.llm_resolver.aclose()


async def warm_up_local_llm(clients: ClientContainer) -> None:
    """
    Load the local model the planner uses, so the first requests after
    startup don't wait for a cold load (~80 s on a CPU host, longer than
    PLANNER_TIMEOUT_S; review R18). Run in the background by main.py's
    lifespan. Logs how long it took; a failure (Ollama down) is logged
    and never raised (the planner fails over, if configured to).
    """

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
