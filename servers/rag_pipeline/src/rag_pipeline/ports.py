"""
Ports: what rag_pipeline needs from its host, as Protocols.

rag_pipeline imports nothing from the backend. Everything it used to
import from there is a port defined here, which the backend implements
and injects from its composition root (servers/backend/src/wiring/).
Each port has a no-op or neutral default so the package also runs on
its own (tests, offline tools); the backend always passes the real one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Any, Literal, Protocol

# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------


class EmbeddingCache(Protocol):
    """
    Key-value cache for embedding vectors (CachingEmbeddingProvider). The
    backend passes its shared cache (adapters/cache: in-process, or Redis
    that fails open, so an unreachable cache is a miss, never an error).
    """

    async def get(self, key: str) -> Any | None: ...

    async def set(self, key: str, value: Any, ttl: int = 3600) -> None: ...


# ---------------------------------------------------------------------------
# Request deadline
# ---------------------------------------------------------------------------

# Seconds left before the current request's deadline, or None when there is
# none. The backend passes core.deadline.remaining_seconds (a contextvar
# set per chat turn); offline callers have no deadline.
RemainingSeconds = Callable[[], float | None]


def no_deadline() -> float | None:
    return None


# ---------------------------------------------------------------------------
# Observability
# ---------------------------------------------------------------------------


class RetrievalMetrics(Protocol):
    """Counts hybrid searches by the mode they ran in (full or degraded)."""

    def record_retrieval(self, *, mode: str) -> None: ...


class CacheMetrics(Protocol):
    """Counts embedding-cache lookups (hits and misses)."""

    def record_cache_request(
        self,
        *,
        result: Literal["hit", "miss"],
        cache: str,
        count: int = 1,
    ) -> None: ...


class SpanLike(Protocol):
    """The part of an OpenTelemetry span rag_pipeline uses."""

    def set_attribute(self, key: str, value: Any) -> None: ...


class SpanFactory(Protocol):
    """
    Opens a span around a block: span(name, attributes=...) as a context
    manager yielding the span. The backend passes
    adapters.observability.tracing.span (records an exception, then
    re-raises).
    """

    def __call__(
        self,
        name: str,
        *,
        attributes: dict[str, Any] | None = None,
    ) -> AbstractContextManager[SpanLike]: ...


class _NoopMetrics:
    def record_retrieval(self, *, mode: str) -> None:
        return None

    def record_cache_request(
        self,
        *,
        result: Literal["hit", "miss"],
        cache: str,
        count: int = 1,
    ) -> None:
        return None


class _NoopSpan:
    def set_attribute(self, key: str, value: Any) -> None:
        return None


@contextmanager
def _noop_span(
    name: str,
    *,
    attributes: dict[str, Any] | None = None,
) -> Iterator[SpanLike]:
    yield _NoopSpan()


# Satisfies both RetrievalMetrics and CacheMetrics.
NOOP_METRICS = _NoopMetrics()
noop_span: SpanFactory = _noop_span
