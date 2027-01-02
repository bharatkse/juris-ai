"""
A user's own connections, and a vendor's question about a message they
approved, asked of the MCP gateway with a token that names the user.

Nothing here is repeated. What the gateway answers can hold an address or a
message's text, so neither it nor an error's text is logged.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any, Protocol, TypeVar
from urllib.parse import quote

import httpx2
from pydantic import TypeAdapter, ValidationError

from adapters.observability.logger import get_logger
from core.dto.clients.connection import (
    AnsweredDTO,
    ConnectionStatusDTO,
    QuestionDTO,
    StartedSignInDTO,
)
from core.exceptions.mcp import (
    AlreadyConnectedError,
    ConnectionsUnavailableError,
    IntegrationNotAvailableError,
)

log = get_logger(__name__)

T = TypeVar("T")

_STATUS = TypeAdapter(ConnectionStatusDTO)
_STATUSES = TypeAdapter(dict[str, tuple[ConnectionStatusDTO, ...]])
_STARTED = TypeAdapter(StartedSignInDTO)
_QUESTION = TypeAdapter(QuestionDTO)
_ANSWERED = TypeAdapter(AnsweredDTO)
_FIELDS = TypeAdapter(dict[str, Any])


def _path(integration: str) -> str:
    """Part of an address, whoever named it."""

    return f"/connections/{quote(integration, safe='')}"


class ConnectionTokens(Protocol):
    async def issue_for_connections(self, *, user_id: str) -> str:
        """Raises if the user has no role."""
        ...


class GatewayConnectionsClient:
    def __init__(
        self,
        *,
        base_url: str,
        tokens: ConnectionTokens,
        timeout_s: float,
        # For the user's answer, which makes the call that sends.
        send_timeout_s: float,
        transport_factory: Callable[[], httpx2.AsyncBaseTransport] = httpx2.AsyncHTTPTransport,
    ) -> None:
        self._base_url = base_url
        self._tokens = tokens
        self._timeout_s = timeout_s
        self._send_timeout_s = send_timeout_s
        self._transport_factory = transport_factory

    async def all(self, *, user_id: str) -> tuple[ConnectionStatusDTO, ...]:
        """Every integration, also those that aren't set up."""

        answer = await self._ask("GET", "/connections", _STATUSES, user_id=user_id)
        return answer.get("integrations", ())

    async def status(self, integration: str, *, user_id: str) -> ConnectionStatusDTO:
        return await self._ask("GET", _path(integration), _STATUS, user_id=user_id)

    async def start(self, integration: str, *, user_id: str) -> StartedSignInDTO:
        return await self._ask("POST", f"{_path(integration)}/start", _STARTED, user_id=user_id)

    async def finish(
        self, integration: str, *, user_id: str, state: str, browser: str, code: str
    ) -> str:
        """What came of it, in the gateway's words (api/schemas/connections.py)."""

        answer = await self._ask(
            "POST",
            f"{_path(integration)}/finish",
            _FIELDS,
            user_id=user_id,
            json={"state": state, "browser": browser, "code": code},
        )
        return str(answer.get("result"))

    async def disconnect(self, integration: str, *, user_id: str) -> bool:
        """Whether the vendor was told too. The connection is gone either way."""

        answer = await self._ask("DELETE", _path(integration), _FIELDS, user_id=user_id)
        return answer.get("revoked") is True

    async def question(self, *, approval_id: str, user_id: str) -> QuestionDTO:
        return await self._ask("GET", f"/confirmations/{approval_id}", _QUESTION, user_id=user_id)

    async def answer(self, *, approval_id: str, user_id: str, allow: bool) -> AnsweredDTO:
        """
        ConnectionsUnavailableError with ``reached`` leaves open whether the message
        went out.
        """

        return await self._ask(
            "POST",
            f"/confirmations/{approval_id}",
            _ANSWERED,
            user_id=user_id,
            timeout_s=self._send_timeout_s,
            json={"allow": allow},
        )

    async def _ask(
        self,
        method: str,
        path: str,
        answer: TypeAdapter[T],
        *,
        user_id: str,
        timeout_s: float | None = None,
        **request: Any,
    ) -> T:
        limit = timeout_s or self._timeout_s
        status: int | None = None
        sent = False
        try:
            bearer = await self._tokens.issue_for_connections(user_id=user_id)
            async with (
                asyncio.timeout(limit),
                httpx2.AsyncClient(
                    transport=self._transport_factory(),
                    timeout=limit,
                    follow_redirects=False,
                    trust_env=False,
                ) as client,
            ):
                sent = True
                response = await client.request(
                    method,
                    self._base_url + path,
                    headers={"Authorization": f"Bearer {bearer}"},
                    **request,
                )
            status = response.status_code
            if status == httpx2.codes.OK:
                return answer.validate_json(response.content)
        except (httpx2.HTTPError, TimeoutError, ValidationError, ValueError) as exc:
            if isinstance(exc, httpx2.ConnectError | httpx2.ConnectTimeout):
                sent = False
            self._note(method, status, type(exc).__name__)
            raise ConnectionsUnavailableError(reached=sent) from None

        if status == httpx2.codes.NOT_FOUND:
            raise IntegrationNotAvailableError
        if status == httpx2.codes.CONFLICT and b"already_connected" in response.content:
            raise AlreadyConnectedError
        self._note(method, status, None)
        raise ConnectionsUnavailableError

    def _note(self, method: str, status: int | None, error_type: str | None) -> None:
        log.error(
            "The MCP gateway did not answer a request about a user's connection.",
            extra={
                "operation": "user_connection",
                "method": method,
                "status": status,
                "error_type": error_type,
            },
        )
