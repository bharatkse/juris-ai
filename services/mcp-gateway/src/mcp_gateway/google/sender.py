"""
Sends an approved email through the user's own Gmail, in at most two calls.

The first call usually doesn't send: Google asks the user first. It can send,
though, so it is claimed like a send and never repeated. The second carries the
user's "Allow once", is made at most once, and only after everything was checked
again. Google's question is shown to the user as it is; nothing here answers it
for them.

Order before the first call: the approved account, the message, an access
token, the tool's definition, the day's requests; then the switches and the
claim (sends/store.py), in one transaction with a last look at the connection.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from juris_crypto import CryptoError, KeyRing
from mcp.types import CallToolResult, TextContent, Tool
from sqlalchemy import delete, insert, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from mcp_gateway.errors import (
    AdminBlockedError,
    AskedAgainError,
    ConfirmationMismatchError,
    ConfirmationNeededError,
    ConnectionChangedError,
    ConnectionMissingError,
    ConnectionUnavailableError,
    DeclinedError,
    GatewayError,
    GoogleBlockedError,
    OutcomeUnknownError,
    ToolQuarantinedError,
)
from mcp_gateway.google.budget import RequestBudget, made_now
from mcp_gateway.google.client import Answer, GoogleMcpClient, Meaning, Question
from mcp_gateway.google.connections import (
    DATABASE_ERRORS,
    ConnectionStore,
    ConnectionsUnavailableError,
    holds,
    release_waiting,
)
from mcp_gateway.google.message import check_message, expected_question, is_about
from mcp_gateway.google.oauth import ConnectionEndedError, GoogleOAuth, GoogleUnavailableError
from mcp_gateway.google.tables import (
    ACTIVE,
    open_columns,
    open_questions,
    sealed_columns,
    vendor_details,
)
from mcp_gateway.registry.models import ServerEntry, ToolEntry
from mcp_gateway.registry.schema_hash import tool_schema_hash
from mcp_gateway.sends.store import ApprovalStore

logger = logging.getLogger(__name__)

# How long the user has to answer. Google itself keeps a question for 7 days.
QUESTION_LIFETIME = timedelta(hours=24)
ACCEPTED = "Accepted by Gmail."
_REFUSALS: dict[Meaning, type[GatewayError]] = {
    Meaning.DECLINED: DeclinedError,
    Meaning.ADMIN_BLOCKED: AdminBlockedError,
    Meaning.BLOCKED: GoogleBlockedError,
}


def second_request(token_id: str) -> str:
    """The reserved request for the confirming call (budget.py)."""

    return f"{token_id[:60]}:confirm"


@dataclass(frozen=True, slots=True, repr=False)
class Draft:
    """An approved email that passed every check, with what the call needs."""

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

    @property
    def shown(self) -> str:
        """Google's text, compared with this one when it came."""

        return expected_question(self.arguments)


class GmailSender:
    def __init__(
        self,
        *,
        server: ServerEntry,
        client: GoogleMcpClient,
        oauth: GoogleOAuth,
        connections: ConnectionStore,
        approvals: ApprovalStore,
        budget: RequestBudget,
        engine: AsyncEngine,
        keys: KeyRing,
        allowed_recipients: frozenset[str],
        tool_ttl_s: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._server = server
        self._client = client
        self._oauth = oauth
        self._connections = connections
        self._approvals = approvals
        self._budget = budget
        # With the writer's role.
        self._engine = engine
        self._keys = keys
        self._allowed_recipients = allowed_recipients
        self._tool_ttl_s = tool_ttl_s
        self._clock = clock
        self._tools: dict[str, Tool] = {}
        self._tools_until = 0.0
        self._tools_lock = asyncio.Lock()

    def known_tools(self) -> dict[str, Tool]:
        """As last checked for a send. Nobody else makes us ask."""

        return dict(self._tools) if self._clock() < self._tools_until else {}

    # --- The first call -----------------------------------------------------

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
        """Every GatewayError here means "not sent". Reserves both requests."""

        token = await self._checked_token(
            user_id=user_id,
            connection_id=connection_id,
            account=account,
            arguments=arguments,
            tool=tool,
        )
        draft = Draft(
            user_id=user_id,
            agent=agent,
            connection_id=connection_id,
            approval_id=approval_id,
            token_id=token_id,
            call_id=call_id,
            arguments=arguments,
            access_token=token,
        )
        await self._budget.reserve(call_id, draft.second_request)
        return draft

    async def drop(self, draft: Draft) -> None:
        """It wasn't claimed, so no call is made."""

        await self._budget.give_back(draft.call_id, draft.second_request)

    async def still_connected(self, connection: AsyncConnection, draft: Draft) -> None:
        """In the claim's transaction: from now on, ending it waits for the claim."""

        if not await holds(connection, draft.connection_id):
            raise ConnectionMissingError

    async def call(self, draft: Draft, *, tool: ToolEntry, account: str) -> CallToolResult:
        """
        The claimed first call. ConfirmationNeededError once the claim waits for
        the user; any other GatewayError says by its outcome what is certain.
        """

        answer = await self._client.send(draft.access_token, tool.name, draft.arguments)
        if answer.meaning is not Meaning.ASKED:
            await self._budget.give_back(draft.second_request)
            return await self._result(draft, answer)

        question = answer.question
        if question is None or not is_about(question.text, question.title, draft.arguments):
            await self._budget.give_back(draft.second_request)
            logger.error("google_question_mismatch", extra={"fields": {"call_id": draft.call_id}})
            raise ConfirmationMismatchError

        async def keep(connection: AsyncConnection) -> None:
            await self.still_connected(connection, draft)
            now = datetime.now(UTC)
            content = {
                "arguments": draft.arguments,
                "account": account,
                "title": question.title,
                "text": question.text,
                "state": question.state,
            }
            await connection.execute(
                insert(open_questions).values(
                    approval_id=draft.approval_id,
                    user_id=draft.user_id,
                    connection_id=draft.connection_id,
                    token_id=draft.token_id,
                    server=self._server.name,
                    tool=tool.name,
                    agent=draft.agent,
                    asked_at=now,
                    expires_at=now + QUESTION_LIFETIME,
                    **sealed_columns(
                        open_questions,
                        draft.approval_id,
                        json.dumps(content),
                        user_id=draft.user_id,
                        keys=self._keys,
                    ),
                )
            )

        try:
            await self._approvals.wait(token_id=draft.token_id, also=keep)
        except Exception:
            await self._budget.give_back(draft.second_request)
            raise
        raise ConfirmationNeededError

    # --- The user's answer --------------------------------------------------

    async def question(self, *, approval_id: str, user_id: str) -> OpenQuestion | None:
        """None: there is none (any more). ConnectionsUnavailableError."""

        try:
            async with self._engine.connect() as connection:
                row = (
                    await connection.execute(
                        select(open_questions).where(
                            open_questions.c.approval_id == approval_id,
                            open_questions.c.user_id == user_id,
                        )
                    )
                ).first()
            if row is None:
                return None
            if row.expires_at <= datetime.now(UTC):
                await self._let_go(approval_id, row.token_id)
                return None
            content = json.loads(
                open_columns(
                    open_questions, approval_id, row._mapping, user_id=user_id, keys=self._keys
                )
            )
        except (*DATABASE_ERRORS, CryptoError) as exc:
            logger.error(
                "open_question_unavailable", extra={"fields": {"error_type": type(exc).__name__}}
            )
            raise ConnectionsUnavailableError from None
        return OpenQuestion(
            approval_id=approval_id,
            user_id=user_id,
            agent=row.agent,
            connection_id=row.connection_id,
            token_id=row.token_id,
            server=row.server,
            tool=row.tool,
            expires_at=row.expires_at,
            arguments=content["arguments"],
            account=content["account"],
            question=Question(title=content["title"], text=content["text"], state=content["state"]),
        )

    async def _let_go(self, approval_id: str, token_id: str) -> None:
        """Nobody answered in time. upkeep.py does the same for those nobody asks for."""

        async with self._engine.begin() as connection:
            await connection.execute(
                delete(open_questions).where(open_questions.c.approval_id == approval_id)
            )
            await release_waiting(connection, [token_id])

    async def prepare_answer(
        self, question: OpenQuestion, *, tool: ToolEntry, call_id: str
    ) -> Draft:
        """All checks once more, for "Allow once". Nothing changes if one fails."""

        token = await self._checked_token(
            user_id=question.user_id,
            connection_id=question.connection_id,
            account=question.account,
            arguments=question.arguments,
            tool=tool,
        )
        return Draft(
            user_id=question.user_id,
            agent=question.agent,
            connection_id=question.connection_id,
            approval_id=question.approval_id,
            token_id=question.token_id,
            call_id=call_id,
            arguments=question.arguments,
            access_token=token,
            allowed=question.question,
        )

    async def take_question(self, connection: AsyncConnection, draft: Draft) -> None:
        """
        In the transaction that lets the one confirming call go: Google's
        state is read by nobody after it.
        """

        await self.still_connected(connection, draft)
        await connection.execute(
            delete(open_questions).where(open_questions.c.approval_id == draft.approval_id)
        )
        await made_now(connection, draft.second_request)

    async def decline(self, question: OpenQuestion) -> None:
        """Google isn't told: without an answer it never sends."""

        async def drop(connection: AsyncConnection) -> None:
            await connection.execute(
                delete(open_questions).where(open_questions.c.approval_id == question.approval_id)
            )

        await self._approvals.decline(token_id=question.token_id, also=drop)
        await self._budget.give_back(second_request(question.token_id))

    async def confirm(self, draft: Draft, *, tool: ToolEntry) -> CallToolResult:
        answer = await self._client.send(
            draft.access_token, tool.name, draft.arguments, allowed=draft.allowed
        )
        if answer.meaning is Meaning.ASKED:
            raise AskedAgainError
        return await self._result(draft, answer)

    # ------------------------------------------------------------------------

    async def _checked_token(
        self,
        *,
        user_id: str,
        connection_id: str,
        account: str,
        arguments: dict[str, Any],
        tool: ToolEntry,
    ) -> str:
        try:
            found = await self._connections.token_of(connection_id, user_id)
            if found is None:
                current = await self._connections.of_user(user_id)
                if current is not None and current.state == ACTIVE:
                    raise ConnectionChangedError
                raise ConnectionMissingError
        except ConnectionsUnavailableError:
            raise ConnectionUnavailableError from None
        connection, refresh_token = found
        assert connection.address is not None  # it is active
        if not any(
            hmac.compare_digest(known, account)
            for known in self._connections.account_hashes(connection.address)
        ):
            raise ConnectionChangedError
        check_message(arguments, sender=connection.address, allowed=self._allowed_recipients)

        try:
            access_token, replaced = await self._oauth.access_token(refresh_token)
        except ConnectionEndedError:
            await self._connections.ended(connection_id, user_id)
            raise ConnectionMissingError from None
        except GoogleUnavailableError:
            raise ConnectionUnavailableError from None
        if replaced is not None:
            await self._connections.replace_token(connection_id, user_id, replaced)
        await self._check_tool(tool, access_token)
        return access_token

    async def _check_tool(self, tool: ToolEntry, access_token: str) -> None:
        async with self._tools_lock:
            if self._clock() >= self._tools_until:
                request_id = f"tools:{uuid.uuid4().hex}"
                await self._budget.reserve(request_id)
                listed = await self._client.list_tools(access_token)
                names = [live.name for live in listed]
                self._tools = {live.name: live for live in listed if names.count(live.name) == 1}
                self._tools_until = self._clock() + self._tool_ttl_s
            live_tool = self._tools.get(tool.name)
        live = tool_schema_hash(live_tool) if live_tool is not None else None
        if live != tool.sha256:
            logger.error(
                "Tool quarantined: its live definition does not match the registry.",
                extra={
                    "fields": {
                        "server": self._server.name,
                        "tool": tool.name,
                        "live_sha256": live,
                    }
                },
            )
            raise ToolQuarantinedError

    async def _result(self, draft: Draft, answer: Answer) -> CallToolResult:
        """Google's own text goes no further than the details kept for support."""

        if answer.meaning is Meaning.SENT:
            return CallToolResult(content=[TextContent(type="text", text=ACCEPTED)])
        await self._keep_details(draft, answer)
        if answer.meaning is Meaning.BLOCKED:
            logger.error("google_blocked_a_send", extra={"fields": {"call_id": draft.call_id}})
        # Documented refusals only. Everything else may have been sent.
        raise _REFUSALS.get(answer.meaning, OutcomeUnknownError)()

    async def _keep_details(self, draft: Draft, answer: Answer) -> None:
        """Only while the user is connected. Never raises."""

        record_id = uuid.uuid4().hex
        values = {
            "id": record_id,
            "user_id": draft.user_id,
            "call_id": draft.call_id,
            "created_at": datetime.now(UTC),
            **sealed_columns(
                vendor_details,
                record_id,
                json.dumps({"meaning": answer.meaning.value, "answer": answer.raw[:20_000]}),
                user_id=draft.user_id,
                keys=self._keys,
            ),
        }
        try:
            async with self._engine.begin() as connection:
                if await holds(connection, draft.connection_id):
                    await connection.execute(insert(vendor_details).values(**values))
        except DATABASE_ERRORS as exc:
            logger.warning(
                "google_details_not_kept", extra={"fields": {"error_type": type(exc).__name__}}
            )
