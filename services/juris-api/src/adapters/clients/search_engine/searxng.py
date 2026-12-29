"""
SearXNG client.

Plain httpx client against the self-hosted SearXNG instance's JSON
API. Not MCP: SearXNG is deployed and owned by Juris-AI itself, and
only Juris-AI code calls it — the same reasoning that moved
rag-server, documents-server, and legal-search-server off MCP. MCP
stays reserved for servers Juris-AI doesn't own the other side of
(clients/mcp/, used for DuckDuckGo, CourtListener, Gmail, Slack).
"""

from __future__ import annotations

import time
from collections.abc import Callable

import httpx

from adapters.observability.logger import get_logger
from core.deadline import remaining_seconds
from core.dto.clients.search_engine import SearchEngineResultDTO
from core.exceptions.client import ClientConnectionError

log = get_logger(__name__)

DEFAULT_ENGINES = ("google", "bing", "yahoo")


class SearxngClient:
    """
    Client for a self-hosted SearXNG instance.
    """

    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float = 10.0,
        circuit_failures: int | None = None,
        circuit_open_seconds: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """
        timeout_seconds bounds each search, capped further by the
        request deadline (core.deadline). After circuit_failures
        consecutive failures -- an HTTP error, a timeout, or a reply in
        which every requested engine was unresponsive -- searches fail
        at once, without a request, for circuit_open_seconds (None: no
        breaker). Settings: SEARXNG_TIMEOUT_S, SEARXNG_CIRCUIT_*.
        """

        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._client = httpx.AsyncClient(timeout=timeout_seconds)
        self._circuit_failures = circuit_failures
        self._circuit_open_seconds = circuit_open_seconds
        self._clock = clock
        self._failures = 0
        self._open_until = 0.0

    def _record(self, *, failed: bool) -> None:
        if not failed:
            self._failures = 0
            return
        if self._circuit_failures is None:
            return
        self._failures += 1
        if self._failures >= self._circuit_failures:
            self._open_until = self._clock() + self._circuit_open_seconds
            self._failures = 0
            log.warning(
                "SearXNG circuit opened.",
                extra={"operation": "searxng_search", "open_seconds": self._circuit_open_seconds},
            )

    async def search(
        self,
        *,
        query: str,
        engines: tuple[str, ...] = DEFAULT_ENGINES,
        limit: int = 5,
    ) -> list[SearchEngineResultDTO]:
        log.debug(
            "SearXNG search engines=%s limit=%d query_length=%d.",
            engines,
            limit,
            len(query),
        )

        if self._circuit_failures is not None and self._clock() < self._open_until:
            raise ClientConnectionError(
                message="SearXNG search skipped: its circuit is open after repeated failures.",
            )

        timeout = self._timeout_seconds
        left = remaining_seconds()
        if left is not None:
            if left <= 0:
                raise ClientConnectionError(message="SearXNG search skipped: no time left.")
            timeout = min(timeout, left)

        try:
            response = await self._client.get(
                f"{self._base_url}/search",
                params={
                    "q": query,
                    "format": "json",
                    "engines": ",".join(engines),
                },
                timeout=timeout,
            )
            response.raise_for_status()
            payload = response.json()

        except (httpx.HTTPError, ValueError) as exc:
            self._record(failed=True)
            log.warning(
                "SearXNG search failed.",
                extra={"operation": "searxng_search", "error_type": type(exc).__name__},
            )
            raise ClientConnectionError(message="SearXNG search failed.") from exc

        # SearXNG answers 200 even when its upstream engines fail; it
        # lists them as [name, reason]. Every requested engine failing is
        # a failed search for the breaker, whatever else came back.
        unresponsive = payload.get("unresponsive_engines") or []
        failed_engines = {str(entry[0]) for entry in unresponsive if entry}
        if unresponsive:
            log.warning(
                "SearXNG engines unresponsive.",
                extra={
                    "operation": "searxng_search",
                    "unresponsive_engines": [
                        f"{entry[0]}: {entry[1] if len(entry) > 1 else ''}"
                        for entry in unresponsive
                        if entry
                    ],
                },
            )
        self._record(failed=set(engines) <= failed_engines)

        raw_results = payload.get("results", [])[:limit]

        return [
            SearchEngineResultDTO(
                title=r.get("title", ""),
                url=r.get("url", ""),
                snippet=r.get("content", ""),
                metadata={"engine": r.get("engine", "unknown")},
            )
            for r in raw_results
            if r.get("url")
        ]

    async def close(self) -> None:
        await self._client.aclose()
