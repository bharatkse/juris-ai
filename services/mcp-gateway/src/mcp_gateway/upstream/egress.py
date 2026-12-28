"""
Which addresses the gateway may call.

Checked in the HTTP transport, so it holds for every request on the wire: a
redirect, a retry or an SDK helper can't go around it.
"""

from __future__ import annotations

import httpx2


class EgressDeniedError(Exception):
    """The address is not on the allowlist. Nothing was sent."""


def _origin(url: str | httpx2.URL) -> tuple[str, str, int]:
    parsed = httpx2.URL(url)
    default_port = {"http": 80, "https": 443}.get(parsed.scheme)
    if default_port is None or not parsed.host or parsed.userinfo:
        raise EgressDeniedError("Only plain http(s) addresses are allowed.")
    return parsed.scheme, parsed.host.lower(), parsed.port or default_port


def assert_egress_allowed(url: str, *, allowed: frozenset[str]) -> None:
    """Raise unless scheme, host and port all match an allowed origin."""

    if _origin(url) not in {_origin(item) for item in allowed}:
        raise EgressDeniedError("This address is not on the egress allowlist.")


class EgressGuardTransport(httpx2.AsyncBaseTransport):
    def __init__(self, inner: httpx2.AsyncBaseTransport, *, allowed: frozenset[str]) -> None:
        self._inner = inner
        self._allowed = allowed

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        assert_egress_allowed(str(request.url), allowed=self._allowed)
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()
