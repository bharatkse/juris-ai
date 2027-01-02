"""
A vendor's open questions about approved calls. While one is open, its claim
waits and nothing has been done. Each integration sees only its own.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from juris_crypto import CryptoError, KeyRing
from sqlalchemy import delete, insert, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from mcp_gateway.connections.integration import Draft, OpenQuestion, Question
from mcp_gateway.connections.store import (
    DATABASE_ERRORS,
    ConnectionsUnavailableError,
    release_waiting,
    still_connected,
)
from mcp_gateway.connections.tables import open_columns, open_questions, sealed_columns
from mcp_gateway.sends.store import ApprovalStore

logger = logging.getLogger(__name__)

# How long the user has to answer. Google itself keeps a question for 7 days.
QUESTION_LIFETIME = timedelta(hours=24)


class OpenQuestions:
    def __init__(
        self,
        *,
        integration: str,
        # With the writer's role.
        engine: AsyncEngine,
        approvals: ApprovalStore,
        keys: KeyRing,
    ) -> None:
        self._integration = integration
        self._engine = engine
        self._approvals = approvals
        self._keys = keys

    async def keep(
        self, draft: Draft, question: Question, *, server: str, tool: str, account: str
    ) -> None:
        """The claim waits from now on. ConnectionMissingError if it has ended."""

        content = {
            "arguments": draft.arguments,
            "account": account,
            "title": question.title,
            "text": question.text,
            "state": question.state,
        }

        async def store(connection: AsyncConnection) -> None:
            await still_connected(connection, draft.connection_id)
            now = datetime.now(UTC)
            await connection.execute(
                insert(open_questions).values(
                    approval_id=draft.approval_id,
                    user_id=draft.user_id,
                    integration=self._integration,
                    connection_id=draft.connection_id,
                    token_id=draft.token_id,
                    server=server,
                    tool=tool,
                    agent=draft.agent,
                    asked_at=now,
                    expires_at=now + QUESTION_LIFETIME,
                    **sealed_columns(
                        open_questions,
                        draft.approval_id,
                        json.dumps(content),
                        user_id=draft.user_id,
                        integration=self._integration,
                        keys=self._keys,
                    ),
                )
            )

        await self._approvals.wait(token_id=draft.token_id, also=store)

    async def find(
        self, *, approval_id: str, user_id: str, shown: Callable[[dict[str, Any]], str]
    ) -> OpenQuestion | None:
        """
        None: there is none (any more). ``shown`` makes the text for the user
        from the call's arguments. ConnectionsUnavailableError.
        """

        try:
            async with self._engine.connect() as connection:
                row = (
                    await connection.execute(
                        select(open_questions).where(
                            open_questions.c.approval_id == approval_id,
                            open_questions.c.user_id == user_id,
                            open_questions.c.integration == self._integration,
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
                    open_questions,
                    approval_id,
                    row._mapping,
                    user_id=user_id,
                    integration=self._integration,
                    keys=self._keys,
                )
            )
        except (*DATABASE_ERRORS, CryptoError) as exc:
            logger.error(
                "open_question_unavailable",
                extra={
                    "fields": {
                        "integration": self._integration,
                        "error_type": type(exc).__name__,
                    }
                },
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
            shown=shown(content["arguments"]),
        )

    async def take(self, connection: AsyncConnection, approval_id: str) -> None:
        """In the confirming call's transaction: nobody reads the vendor's state after it."""

        await connection.execute(
            delete(open_questions).where(open_questions.c.approval_id == approval_id)
        )

    async def decline(self, question: OpenQuestion) -> None:
        """The vendor isn't told: without an answer it does nothing."""

        async def drop(connection: AsyncConnection) -> None:
            await self.take(connection, question.approval_id)

        await self._approvals.decline(token_id=question.token_id, also=drop)

    async def _let_go(self, approval_id: str, token_id: str) -> None:
        """Nobody answered in time. upkeep.py does the same for those nobody asks for."""

        async with self._engine.begin() as connection:
            await self.take(connection, approval_id)
            await release_waiting(connection, [token_id])
