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

import json
import logging
from typing import Any

from mcp.types import CallToolResult, TextContent, Tool
from sqlalchemy.ext.asyncio import AsyncConnection

from mcp_gateway.connections.budget import RequestBudget, made_now
from mcp_gateway.connections.integration import (
    ConnectionEndedError,
    Draft,
    OpenQuestion,
    VendorUnavailableError,
    second_request,
)
from mcp_gateway.connections.questions import OpenQuestions
from mcp_gateway.connections.store import ConnectionStore, still_connected
from mcp_gateway.errors import (
    AdminBlockedError,
    AskedAgainError,
    ConfirmationMismatchError,
    ConfirmationNeededError,
    ConnectionMissingError,
    ConnectionUnavailableError,
    DeclinedError,
    GatewayError,
    OutcomeUnknownError,
    VendorBlockedError,
)
from mcp_gateway.registry.models import ToolEntry
from mcp_gateway.vendors.google.client import Answer, GoogleMcpClient, Meaning
from mcp_gateway.vendors.google.gmail.message import check_message, expected_question, is_about
from mcp_gateway.vendors.google.oauth import GoogleOAuth
from mcp_gateway.vendors.google.tools import CheckedTools

logger = logging.getLogger(__name__)

ACCEPTED = "Accepted by Gmail."
_REFUSALS: dict[Meaning, type[GatewayError]] = {
    Meaning.DECLINED: DeclinedError,
    Meaning.ADMIN_BLOCKED: AdminBlockedError,
    Meaning.BLOCKED: VendorBlockedError,
}


class GmailCalls:
    """A CallHandler (connections/integration.py)."""

    def __init__(
        self,
        *,
        server: str,
        client: GoogleMcpClient,
        tools: CheckedTools,
        oauth: GoogleOAuth,
        connections: ConnectionStore,
        questions: OpenQuestions,
        budget: RequestBudget,
        allowed_recipients: frozenset[str],
    ) -> None:
        self._server = server
        self._client = client
        self._tools = tools
        self._oauth = oauth
        self._connections = connections
        self._questions = questions
        self._budget = budget
        self._allowed_recipients = allowed_recipients

    def known_tools(self) -> dict[str, Tool]:
        return self._tools.known()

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
        """Reserves both requests."""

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
        await self._budget.give_back(draft.call_id, draft.second_request)

    async def still_connected(self, connection: AsyncConnection, draft: Draft) -> None:
        await still_connected(connection, draft.connection_id)

    async def call(self, draft: Draft, *, tool: ToolEntry, account: str) -> CallToolResult:
        answer = await self._client.send(draft.access_token, tool.name, draft.arguments)
        if answer.meaning is not Meaning.ASKED:
            await self._budget.give_back(draft.second_request)
            return await self._result(draft, answer)

        question = answer.question
        if question is None or not is_about(question.text, question.title, draft.arguments):
            await self._budget.give_back(draft.second_request)
            logger.error("google_question_mismatch", extra={"fields": {"call_id": draft.call_id}})
            raise ConfirmationMismatchError
        try:
            await self._questions.keep(
                draft, question, server=self._server, tool=tool.name, account=account
            )
        except Exception:
            await self._budget.give_back(draft.second_request)
            raise
        raise ConfirmationNeededError

    # --- The user's answer --------------------------------------------------

    async def question(self, *, approval_id: str, user_id: str) -> OpenQuestion | None:
        # Google's text was compared with this one when it came.
        return await self._questions.find(
            approval_id=approval_id, user_id=user_id, shown=expected_question
        )

    async def prepare_answer(
        self, question: OpenQuestion, *, tool: ToolEntry, call_id: str
    ) -> Draft:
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
        await self.still_connected(connection, draft)
        await self._questions.take(connection, draft.approval_id)
        await made_now(connection, draft.second_request)

    async def decline(self, question: OpenQuestion) -> None:
        await self._questions.decline(question)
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
        address, refresh_token = await self._connections.approved(
            connection_id, user_id, account=account
        )
        check_message(arguments, sender=address, allowed=self._allowed_recipients)
        try:
            access_token, replaced = await self._oauth.access_token(refresh_token)
        except ConnectionEndedError:
            await self._connections.ended(connection_id, user_id)
            raise ConnectionMissingError from None
        except VendorUnavailableError:
            raise ConnectionUnavailableError from None
        if replaced is not None:
            await self._connections.replace_token(connection_id, user_id, replaced)
        await self._tools.check(tool, access_token)
        return access_token

    async def _result(self, draft: Draft, answer: Answer) -> CallToolResult:
        """Google's own text goes no further than the details kept for support."""

        if answer.meaning is Meaning.SENT:
            return CallToolResult(content=[TextContent(type="text", text=ACCEPTED)])
        await self._connections.keep_details(
            draft.connection_id,
            draft.user_id,
            call_id=draft.call_id,
            text=json.dumps({"meaning": answer.meaning.value, "answer": answer.raw[:20_000]}),
        )
        if answer.meaning is Meaning.BLOCKED:
            logger.error("google_blocked_a_send", extra={"fields": {"call_id": draft.call_id}})
        # Documented refusals only. Everything else may have been sent.
        raise _REFUSALS.get(answer.meaning, OutcomeUnknownError)()
