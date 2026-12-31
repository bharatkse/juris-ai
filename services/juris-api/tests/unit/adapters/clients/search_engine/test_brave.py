"""The Brave client never logs the search query: it can be the user's question."""

from __future__ import annotations

import logging

import httpx
import pytest

from adapters.clients.search_engine.brave import BraveClient
from adapters.observability.logger import _build_formatter
from core.dto.clients.search_engine import SearchEngineRequestDTO
from core.exceptions.client import ClientError

MARKER = "marker-question-about-my-divorce"


@pytest.mark.parametrize("status", [200, 500, None])
async def test_the_query_is_in_no_log_line_or_error(
    status: int | None, caplog: pytest.LogCaptureFixture
) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        assert MARKER in str(request.url)
        if status is None:
            raise RuntimeError(f"broke on {request.url}")
        return httpx.Response(status, json={"web": {"results": []}}, request=request)

    client = BraveClient(api_key="k")
    client._client = httpx.AsyncClient(
        transport=httpx.MockTransport(answer), base_url="https://brave.test"
    )
    error = None

    with caplog.at_level(logging.DEBUG, logger="adapters"):
        try:
            await client.search(request=SearchEngineRequestDTO(query=MARKER, max_results=3))
        except ClientError as exc:
            error = exc

    assert (error is None) == (status == 200)
    assert MARKER not in str(error)
    assert caplog.records
    written = "".join(_build_formatter("json").format(record) for record in caplog.records)
    assert MARKER not in written
