"""
What an integration is made of, and what each part must do. An integration is
a service we support, such as Gmail; a user's own link to it is a connection.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol

from mcp.types import CallToolResult, Tool
from sqlalchemy.ext.asyncio import AsyncConnection

from mcp_gateway.registry.models import ToolEntry

if TYPE_CHECKING:
    from mcp_gateway.connections.budget import RequestBudget
    from mcp_gateway.connections.store import ConnectionStore


# --- Signing in ------------------------------------------------------------------


class VendorUnavailableError(Exception):
    """No usable answer. Says nothing about the connection: try again later."""


class ConnectionEndedError(Exception):
    """The vendor never accepts this token again."""


class SignInRefusedError(Exception):
    """The vendor's answer isn't one we accept."""


@dataclass(frozen=True, slots=True, repr=False)
class SignedIn:
    subject: str
    address: str
    # Whether the user gave every permission asked for. If not, nothing is kept.
    permitted: bool
    # None if the vendor gave none.
    refresh_token: str | None
    access_token: str


class SignIn(Protocol):
    def authorization_url(self, *, state: str, nonce: str, verifier: str) -> str: ...

    async def exchange(self, *, code: str, verifier: str, nonce: str) -> SignedIn:
        """
        VendorUnavailableError or SignInRefusedError. Anything but the
        permissions of this integration is refused.
        """
        ...

    async def revoke(self, token: str) -> bool:
        """Whether the vendor has ended the connection. Never raises."""
        ...


# --- Calls -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True, repr=False)
class Question:
    """What the vendor asks the user before it does what they approved."""

    title: str
    text: str
    # The vendor's own, for the confirming call only.
    state: str


@dataclass(frozen=True, slots=True, repr=False)
class OpenQuestion:
    approval_id: str
    user_id: str
    agent: str
    connection_id: str
    token_id: str
    server: str
    tool: str
    expires_at: datetime
    arguments: dict[str, Any]
    account: str
    question: Question
    # The question's text as the user sees it.
    shown: str


@dataclass(frozen=True, slots=True, repr=False)
class Draft:
    """An approved call that passed every check, with what it needs."""

    user_id: str
    agent: str
    connection_id: str
    approval_id: str
    # Of the claim.
    token_id: str
    call_id: str
    arguments: dict[str, Any]
    access_token: str
    # The user's "Allow once", for the second call.
    allowed: Question | None = None

    @property
    def second_request(self) -> str:
        return second_request(self.token_id)


def second_request(token_id: str) -> str:
    """The reserved request for the confirming call (budget.py)."""

    return f"{token_id[:60]}:confirm"


class CallHandler(Protocol):
    """Makes an integration's calls. The pipeline (pipeline/runner.py) says when."""

    def known_tools(self) -> dict[str, Tool]:
        """As last checked for a call. Listing tools asks the vendor nothing."""
        ...

    async def prepare(
        self,
        *,
        user_id: str,
        agent: str,
        tool: ToolEntry,
        arguments: dict[str, Any],
        approval_id: str,
        connection_id: str,
        account: str,
        token_id: str,
        call_id: str,
    ) -> Draft:
        """Every check before the claim. A GatewayError here means "not sent"."""
        ...

    async def drop(self, draft: Draft) -> None:
        """It wasn't claimed, so no call is made."""
        ...

    async def still_connected(self, connection: AsyncConnection, draft: Draft) -> None:
        """In the claim's transaction: from now on, ending it waits for the claim."""
        ...

    async def call(self, draft: Draft, *, tool: ToolEntry, account: str) -> CallToolResult:
        """
        The claimed call, made once. ConfirmationNeededError once the claim
        waits for the user; any other GatewayError says by its outcome what is
        certain.
        """
        ...

    async def question(self, *, approval_id: str, user_id: str) -> OpenQuestion | None:
        """None: this integration has none open. ConnectionsUnavailableError."""
        ...

    async def prepare_answer(
        self, question: OpenQuestion, *, tool: ToolEntry, call_id: str
    ) -> Draft:
        """All checks once more, for "yes". Nothing changes if one fails."""
        ...

    async def take_question(self, connection: AsyncConnection, draft: Draft) -> None:
        """In the transaction that lets the one confirming call go."""
        ...

    async def decline(self, question: OpenQuestion) -> None: ...

    async def confirm(self, draft: Draft, *, tool: ToolEntry) -> CallToolResult: ...


# --- The whole -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Integration:
    # In addresses and tables, and never changed after the first connection.
    name: str
    # In registry/servers.yaml.
    server: str
    connections: ConnectionStore
    calls: CallHandler
    budget: RequestBudget


class Integrations:
    def __init__(self, *, known: tuple[str, ...], enabled: Mapping[str, Integration]) -> None:
        # Also those that aren't set up here.
        self.known = known
        self._enabled = dict(enabled)

    def enabled(self) -> tuple[Integration, ...]:
        return tuple(self._enabled.values())

    def get(self, name: str) -> Integration | None:
        return self._enabled.get(name)

    def of_server(self, server: str) -> Integration | None:
        return next((found for found in self.enabled() if found.server == server), None)

    async def question(
        self, *, approval_id: str, user_id: str
    ) -> tuple[Integration, OpenQuestion] | None:
        """ConnectionsUnavailableError."""

        for integration in self.enabled():
            asked = await integration.calls.question(approval_id=approval_id, user_id=user_id)
            if asked is not None:
                return integration, asked
        return None
