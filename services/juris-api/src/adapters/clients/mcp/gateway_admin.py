"""
One request of an administrator to the MCP gateway: its audit, or its send
switches. Every request carries a token of its own.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

import httpx2
from pydantic import TypeAdapter, ValidationError

from adapters.observability.logger import get_logger
from core.exceptions.mcp import MCPError

log = get_logger(__name__)

T = TypeVar("T")


class GatewayAdminRequests:
    def __init__(
        self,
        *,
        url: str,
        timeout_s: float,
        transport_factory: Callable[[], httpx2.AsyncBaseTransport],
        # For the log.
        operation: str,
        unavailable: Callable[[], MCPError],
        not_found: Callable[[], MCPError],
    ) -> None:
        self._url = url
        self._timeout_s = timeout_s
        self._transport_factory = transport_factory
        self._operation = operation
        self._unavailable = unavailable
        self._not_found = not_found

    async def send(
        self,
        method: str,
        path: str,
        answer: TypeAdapter[T],
        *,
        token: Callable[[], Awaitable[str]],
        **request: Any,
    ) -> T:
        """Never repeated: ``unavailable`` leaves open whether it was carried out."""

        status: int | None = None
        try:
            bearer = await token()
            async with (
                asyncio.timeout(self._timeout_s),
                httpx2.AsyncClient(
                    transport=self._transport_factory(),
                    timeout=self._timeout_s,
                    follow_redirects=False,
                    trust_env=False,
                ) as client,
            ):
                response = await client.request(
                    method,
                    self._url + path,
                    headers={"Authorization": f"Bearer {bearer}"},
                    **request,
                )
            status = response.status_code
            if status != httpx2.codes.NOT_FOUND:
                response.raise_for_status()
                return answer.validate_json(response.content)
        except (httpx2.HTTPError, TimeoutError, ValidationError, ValueError) as exc:
            # Types only: the text of these can quote what a call carried.
            log.error(
                "The MCP gateway did not answer an administrator's request.",
                extra={
                    "operation": self._operation,
                    "status": status,
                    "error_type": type(exc).__name__,
                },
            )
            raise self._unavailable() from None
        raise self._not_found()
