"""
Brave Search client.
"""

from __future__ import annotations

from typing import Final

from httpx import ConnectError, HTTPStatusError, TimeoutException

from adapters.clients.helper import map_exception
from adapters.clients.http import AsyncHTTPClient
from adapters.clients.search_engine.base import SearchClient
from adapters.observability.error_text import error_text
from adapters.observability.logger import get_logger
from core.dto.clients.search_engine import (
    SearchEngineRequestDTO,
    SearchEngineResponseDTO,
    SearchEngineResultDTO,
)
from core.exceptions.client import (
    ClientConnectionError,
    ClientProviderError,
    ClientRateLimitError,
    ClientTimeoutError,
)

log = get_logger(__name__)


class BraveClient(
    AsyncHTTPClient,
    SearchClient,
):
    """
    Brave Search API client.
    """

    _BASE_URL: Final = "https://api.search.brave.com/res/v1"

    def __init__(
        self,
        *,
        api_key: str,
    ) -> None:
        super().__init__(
            base_url=self._BASE_URL,
            headers={
                "Accept": "application/json",
                "X-Subscription-Token": api_key,
            },
        )

    async def search(
        self,
        *,
        request: SearchEngineRequestDTO,
    ) -> SearchEngineResponseDTO:
        """
        Search the web using Brave Search.
        """

        # Never the query, in logs or errors: it can be the user's question.
        log.info("Searching Brave.")

        try:
            payload = await self.get_json(
                "/web/search",
                params={
                    "q": request.query,
                    "count": request.max_results,
                },
            )

        except Exception as exc:
            log.exception("Brave search failed.")

            raise map_exception(
                exc=exc,
                mappings={
                    TimeoutException: lambda _: ClientTimeoutError(),
                    ConnectError: lambda _: ClientConnectionError(),
                    HTTPStatusError: lambda _: ClientRateLimitError(),
                },
                default=lambda e: ClientProviderError(
                    message=error_text(e),
                ),
            ) from exc

        search_results = payload.get(
            "web",
            {},
        ).get(
            "results",
            [],
        )

        results = tuple(
            SearchEngineResultDTO(
                title=result["title"],
                url=result["url"],
                snippet=result.get(
                    "description",
                    "",
                ),
            )
            for result in search_results
        )

        log.info(
            "Brave search returned %d result(s).",
            len(results),
        )

        return SearchEngineResponseDTO(
            results=results,
            metadata={
                "provider": "brave",
            },
        )
