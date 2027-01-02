"""
Shared by the e2e tests of deleting a conversation: a cleanup and a purge that
only see this test's conversations, and what is stored for them.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from httpx import AsyncClient
from sqlalchemy import delete, func, select, text, update

from adapters.persistence.sqlalchemy.advisory_lock import AdvisoryLock
from adapters.persistence.sqlalchemy.models.agent_run import AgentRun
from adapters.persistence.sqlalchemy.models.cleanup_confirmation import CleanupConfirmation
from adapters.persistence.sqlalchemy.models.message import Message
from adapters.persistence.sqlalchemy.repositories.agent_run import AgentRunRepository
from adapters.persistence.sqlalchemy.session import dispose_engine, engine, session_factory
from application.services.agent_state_cleanup import AgentStateCleanup
from application.services.conversation_purge import ConversationPurge
from wiring.factories.retention import create_retention_log


@dataclass
class Scope:
    """
    ``ids``: the conversations the cleanup may see. ``cleanup`` is what the test
    runs itself, ``app_cleanup`` what the app runs in the background. Each has its
    own name, so its own confirmation and lock: with one name, whichever came
    first did the work and the other found nothing to do.
    """

    name: str = field(default_factory=lambda: f"test-{uuid.uuid4().hex}")
    ids: set[str] = field(default_factory=set)

    @property
    def app_name(self) -> str:
        return f"{self.name}-app"

    def app_cleanup(self) -> AgentStateCleanup:
        return self.cleanup(name=self.app_name)

    def cleanup(self, *, name: str | None = None) -> AgentStateCleanup:
        return AgentStateCleanup(
            session_factory=session_factory,
            lock=AdvisoryLock(engine=engine, prefix="cleanup"),
            run_limit_s=360,
            name=name or self.name,
            conversation_ids=self.ids,
        )

    @property
    def purge_name(self) -> str:
        return f"{self.name}-purge"

    def purge(
        self, days: int | None = 30, *, limit: int = 100, keys: bool = True
    ) -> ConversationPurge:
        return ConversationPurge(
            session_factory=session_factory,
            lock=AdvisoryLock(engine=engine, prefix="cleanup"),
            days=days,
            sending_s=80,
            records=create_retention_log() if keys else None,
            name=self.purge_name,
            state_cleanup_name=self.name,
            conversation_ids=self.ids,
            limit=limit,
        )

    async def confirm_purge(self, days: int = 30) -> None:
        async with session_factory() as session:
            await session.merge(
                CleanupConfirmation(name=self.purge_name, confirmed_by="test", period_days=days)
            )
            await session.commit()

    async def confirm(self, *, name: str | None = None) -> None:
        async with session_factory() as session:
            session.add(CleanupConfirmation(name=name or self.name, confirmed_by="test"))
            await session.commit()

    async def confirm_app(self) -> None:
        await self.confirm(name=self.app_name)

    async def unconfirm(self) -> None:
        async with session_factory() as session:
            await session.execute(
                delete(CleanupConfirmation).where(
                    CleanupConfirmation.name.in_((self.name, self.app_name, self.purge_name))
                )
            )
            await session.commit()


async def runs_of(conversation_id: str) -> list[AgentRun]:
    async with session_factory() as session:
        result = await session.scalars(
            select(AgentRun)
            .where(AgentRun.conversation_id == conversation_id)
            .order_by(AgentRun.created_at)
        )
        return list(result)


async def state_rows(*thread_ids: str) -> dict[str, int]:
    async with session_factory() as session:
        return await AgentRunRepository(session=session).count_state(thread_ids)


async def has_state(thread_id: str) -> bool:
    return any((await state_rows(thread_id)).values())


async def saved_state(thread_id: str) -> bytes:
    """What LangGraph saved of a turn's steps, as stored."""

    async with session_factory() as session:
        blobs = await session.scalars(
            text("select blob from checkpoint_writes where thread_id = :thread_id"),
            {"thread_id": thread_id},
        )
        return b"\n".join(bytes(blob) for blob in blobs)


async def set_run(thread_id: str, **values: object) -> None:
    async with session_factory() as session:
        await session.execute(
            update(AgentRun).where(AgentRun.thread_id == thread_id).values(**values)
        )
        await session.commit()


async def pass_time_limit(thread_id: str) -> None:
    await set_run(thread_id, active_until=datetime.now(UTC) - timedelta(seconds=1))


async def write_late(thread_id: str) -> None:
    """What a worker that was stalled writes, whatever happened meanwhile."""

    async with session_factory() as session:
        await session.execute(
            text(
                "insert into checkpoint_writes"
                " (thread_id, checkpoint_id, task_id, idx, channel, blob)"
                " values (:thread_id, 'late', 'late', 0, 'late', ''::bytea)"
            ),
            {"thread_id": thread_id},
        )
        await session.commit()


async def message_count(conversation_id: str) -> int:
    async with session_factory() as session:
        return int(
            await session.scalar(
                select(func.count())
                .select_from(Message)
                .where(Message.conversation_id == conversation_id)
            )
            or 0
        )


async def new_conversation(client: AsyncClient, user: dict) -> str:
    response = await client.post("/api/v1/conversations", json={}, headers=user["headers"])
    assert response.status_code == 201, response.text
    return str(response.json()["data"]["id"])


async def delete_conversation(client: AsyncClient, conversation_id: str, user: dict):
    response = await client.delete(
        f"/api/v1/conversations/{conversation_id}", headers=user["headers"]
    )
    assert response.status_code in (200, 204), response.text
    return response


async def someone_waits_for_a_lock() -> None:
    """Until another connection to this database waits for a lock."""

    async with asyncio.timeout(10), session_factory() as session:
        while True:
            waiting = await session.scalar(
                text(
                    "select count(*) from pg_stat_activity where wait_event_type = 'Lock' "
                    "and datname = current_database()"
                )
            )
            await session.rollback()
            if waiting:
                return
            await asyncio.sleep(0.05)


@asynccontextmanager
async def scoped() -> AsyncIterator[Scope]:
    scope = Scope()
    try:
        yield scope
    finally:
        await scope.unconfirm()
        # Opened after the client closed the engine; the next test has another loop.
        await dispose_engine()
