"""
The RAG pipeline as a runtime-switchable resource (``rag.enabled``).

- RAG on at startup with ``rag.preload`` (the default): the embedding and
  reranker models are built at startup, as before runtime settings, and
  their weights loaded in the background (warm_up(), started by main.py).
- RAG off at startup: nothing is built.
- Switched on later: the models are built on first use (or right away in
  the background when ``rag.preload``), off the event loop, behind a lock.
  Until then capabilities report ``initializing``; a failed build reports
  ``unavailable`` and a request that needs RAG gets RagUnavailableError
  (503 RAG_UNAVAILABLE). The setting itself is never flipped back.
- Switched off: new turns don't see the retriever and make no retrieval,
  embedding or reranker calls (the guards are the callables below, read
  per turn). Models already loaded stay in memory: unloading and reloading
  ~10 s of model on every toggle is not worth the memory it frees.

LazyHybridRetriever and SwitchableEmbeddingProvider stand in for the
pipeline's objects, so tools and services are built once and still follow
the setting.

This module is the single guard in front of juris_rag: it imports the
package (through wiring.factories.rag, in build_rag_pipeline() below, and
wiring.rag_errors) only when the pipeline is built or used. With
RAG_ENABLED=false nothing here builds it, so the app never imports
juris_rag, sentence-transformers or a model
(tests/unit/wiring/test_rag_off_imports.py).
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import TYPE_CHECKING, Any, Literal

from adapters.observability.logger import get_logger
from core.embeddings import (
    DEFAULT_EMBEDDING_DIMENSION,
    DEFAULT_EMBEDDING_MODEL,
    EmbeddingInfo,
    EmbeddingMetadata,
)
from core.exceptions.rag import RagDisabledError, RagUnavailableError
from core.runtime_config import RuntimeConfig, current_runtime_config

if TYPE_CHECKING:
    from juris_rag import RetrievalResult

    from adapters.cache.base import AbstractCache
    from config.settings import Settings
    from wiring.factories.rag import RAGPipeline

log = get_logger(__name__)

RagStatus = Literal["enabled", "initializing", "unavailable", "disabled"]


def build_rag_pipeline(*, settings: Settings, cache: AbstractCache) -> RAGPipeline:
    """
    Build the pipeline, importing juris_rag (and its models' libraries)
    only now: the lazy import behind the rag.enabled guard.
    """

    from wiring.factories.rag import build_rag_pipeline as build

    return build(settings=settings, cache=cache)


class RagRuntime:
    def __init__(self, *, settings: Settings, cache: AbstractCache) -> None:
        self._settings = settings
        self._cache = cache
        self._pipeline: RAGPipeline | None = None
        self._lock = asyncio.Lock()
        self._building = False
        self._failed: str | None = None
        self._background: asyncio.Task[None] | None = None

    @property
    def pipeline(self) -> RAGPipeline | None:
        return self._pipeline

    def build_at_startup(self) -> None:
        """Startup preload, synchronously, exactly as before runtime settings."""

        self._pipeline = build_rag_pipeline(settings=self._settings, cache=self._cache)

    async def warm_up(self) -> None:
        """
        Load the models' weights now, in a worker thread, so the first
        search or answer check doesn't load them inside a request (a cold
        model load or download held a turn for 4+ minutes on 2026-12-06).
        Nothing to do while the pipeline isn't built. A failure is retried
        (RAG_WARM_UP_ATTEMPTS, RAG_WARM_UP_RETRY_S apart), then only logged:
        the models then load on first use, as before.
        """

        pipeline = self._pipeline
        if pipeline is None:
            return
        attempts = self._settings.features.RAG_WARM_UP_ATTEMPTS
        started = time.monotonic()
        for attempt in range(1, attempts + 1):
            try:
                await asyncio.to_thread(pipeline.warm_up)
                break
            except Exception as exc:
                last = attempt == attempts
                log.warning(
                    "RAG model warm-up failed; the models load on first use."
                    if last
                    else "RAG model warm-up failed; retrying.",
                    extra={
                        "operation": "rag_warm_up",
                        "error_type": type(exc).__name__,
                        "attempt": attempt,
                        "attempts": attempts,
                        "duration_seconds": round(time.monotonic() - started, 1),
                    },
                )
                if last:
                    return
                await asyncio.sleep(self._settings.features.RAG_WARM_UP_RETRY_S)
        log.info(
            "RAG models warmed up.",
            extra={
                "operation": "rag_warm_up",
                "duration_seconds": round(time.monotonic() - started, 1),
            },
        )

    async def ensure_ready(self) -> RAGPipeline:
        if self._pipeline is not None:
            return self._pipeline
        async with self._lock:
            if self._pipeline is not None:
                return self._pipeline
            self._building = True
            try:
                log.info("Loading RAG models.", extra={"operation": "rag_runtime_build"})
                self._pipeline = await asyncio.to_thread(
                    build_rag_pipeline, settings=self._settings, cache=self._cache
                )
                self._failed = None
                log.info("RAG models loaded.", extra={"operation": "rag_runtime_build"})
            except Exception as exc:
                self._failed = type(exc).__name__
                log.exception(
                    "RAG models failed to load.",
                    extra={"operation": "rag_runtime_build", "error_type": self._failed},
                )
                raise RagUnavailableError() from exc
            finally:
                self._building = False
        return self._pipeline

    def status(self, config: RuntimeConfig) -> RagStatus:
        if not config.rag_enabled:
            return "disabled"
        if self._pipeline is not None:
            return "enabled"
        if self._failed is not None and not self._building:
            return "unavailable"
        return "initializing"

    async def on_settings_change(self, old: RuntimeConfig, new: RuntimeConfig) -> None:
        """Start the model build in the background when RAG is switched on."""

        if new.rag_enabled and not old.rag_enabled and self._pipeline is None:
            if self._settings.features.RAG_PRELOAD:
                self._background = asyncio.create_task(self._build_quietly())

    async def _build_quietly(self) -> None:
        with contextlib.suppress(RagUnavailableError):
            await self.ensure_ready()
            await self.warm_up()

    def require_enabled(self) -> None:
        if not current_runtime_config().rag_enabled:
            raise RagDisabledError()


class LazyHybridRetriever:
    """HybridRetriever.retrieve() that builds the pipeline on first use."""

    def __init__(self, runtime: RagRuntime) -> None:
        self._runtime = runtime

    async def retrieve(self, *, query: str, top_k: int, **kwargs: Any) -> list[RetrievalResult]:
        self._runtime.require_enabled()
        pipeline = await self._runtime.ensure_ready()
        from wiring.rag_errors import backend_rag_errors

        # juris_rag's errors become core/exceptions/rag.py's here
        # (RetrieverTool catches core RetrievalUnavailableError).
        with backend_rag_errors():
            return await pipeline.hybrid_retriever.retrieve(query=query, top_k=top_k, **kwargs)


class SwitchableEmbeddingProvider:
    """
    EmbeddingProviderProtocol that follows ``rag.enabled``: RagDisabledError
    (409 RAG_DISABLED) while it is off, the pipeline's provider (built on
    first use) while it is on.
    """

    def __init__(self, runtime: RagRuntime) -> None:
        self._runtime = runtime

    @property
    def metadata(self) -> EmbeddingInfo:
        pipeline = self._runtime.pipeline
        if pipeline is not None:
            return pipeline.embedding_provider.metadata
        return EmbeddingMetadata(
            model_name=DEFAULT_EMBEDDING_MODEL,
            dimension=DEFAULT_EMBEDDING_DIMENSION,
        )

    async def embed(self, *, texts: list[str]) -> list[list[float]]:
        self._runtime.require_enabled()
        pipeline = await self._runtime.ensure_ready()
        from wiring.rag_errors import backend_rag_errors

        with backend_rag_errors():
            return await pipeline.embedding_provider.embed(texts=texts)

    async def embed_one(self, *, text: str) -> list[float]:
        self._runtime.require_enabled()
        pipeline = await self._runtime.ensure_ready()
        from wiring.rag_errors import backend_rag_errors

        with backend_rag_errors():
            return await pipeline.embedding_provider.embed_one(text=text)
