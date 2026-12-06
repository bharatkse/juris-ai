"""
Ports: what rag_pipeline needs from its host, as Protocols.

rag_pipeline imports nothing from the backend. Everything it used to
import from there is a port defined here, which the backend implements
and injects from its composition root (servers/backend/src/wiring/).
Each port has a no-op or neutral default so the package also runs on
its own (tests, offline tools); the backend always passes the real one.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Any, Literal, Protocol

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
