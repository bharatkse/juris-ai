"""
A user's own Gmail connection, and Google's question about an email they
approved, asked of the MCP gateway with a token that names the user.

Nothing here is repeated. What the gateway answers can hold an address or a
message's text, so neither it nor an error's text is logged.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any, Protocol, TypeVar

import httpx2
from pydantic import TypeAdapter, ValidationError

from adapters.observability.logger import get_logger
from core.dto.clients.gmail_connection import (
    AnsweredDTO,
    GmailStatusDTO,
    QuestionDTO,
    StartedSignInDTO,
)
from core.exceptions.mcp import (
    AlreadyConnectedError,
    ConnectionsUnavailableError,
    GmailNotAvailableError,
)

log = get_logger(__name__)

T = TypeVar("T")

_STATUS = TypeAdapter(GmailStatusDTO)
_STARTED = TypeAdapter(StartedSignInDTO)
_QUESTION = TypeAdapter(QuestionDTO)
_ANSWERED = TypeAdapter(AnsweredDTO)
_FIELDS = TypeAdapter(dict[str, Any])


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

    async def status(self, *, user_id: str) -> GmailStatusDTO:
        return await self._ask("GET", "/connections/gmail", _STATUS, user_id=user_id)

    async def start(self, *, user_id: str) -> StartedSignInDTO:
        return await self._ask("POST", "/connections/gmail/start", _STARTED, user_id=user_id)

    async def finish(self, *, user_id: str, state: str, browser: str, code: str) -> str:
        """What came of it, in the gateway's words (api/schemas/connections.py)."""

        answer = await self._ask(
            "POST",
            "/connections/gmail/finish",
            _FIELDS,
            user_id=user_id,
            json={"state": state, "browser": browser, "code": code},
        )
        return str(answer.get("result"))

    async def disconnect(self, *, user_id: str) -> bool:
        """Whether Google was told too. The connection is gone either way."""

        answer = await self._ask("DELETE", "/connections/gmail", _FIELDS, user_id=user_id)
        return answer.get("revoked") is True

    async def question(self, *, approval_id: str, user_id: str) -> QuestionDTO:
        return await self._ask("GET", f"/confirmations/{approval_id}", _QUESTION, user_id=user_id)

    async def answer(self, *, approval_id: str, user_id: str, allow: bool) -> AnsweredDTO:
        """
        ConnectionsUnavailableError with ``reached`` leaves open whether the email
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
            raise GmailNotAvailableError
        if status == httpx2.codes.CONFLICT and b"already_connected" in response.content:
            raise AlreadyConnectedError
        self._note(method, status, None)
        raise ConnectionsUnavailableError

    def _note(self, method: str, status: int | None, error_type: str | None) -> None:
        log.error(
            "The MCP gateway did not answer a request about a Gmail connection.",
            extra={
                "operation": "gmail_connection",
                "method": method,
                "status": status,
                "error_type": error_type,
            },
        )
