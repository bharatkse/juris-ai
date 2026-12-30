"""
Records which conversation an agent run belongs to, and stops the run when that
conversation is deleted.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.observability.logger import get_logger
from adapters.persistence.sqlalchemy.repositories.agent_run import AgentRunRepository
from adapters.persistence.sqlalchemy.repositories.conversation import ConversationRepository
from core.exceptions.httpx import ConversationDeletedError
from core.utils.datetime import utcnow

logger = get_logger(__name__)

# Added to a run's own time limit: how much later than that it may still be
# writing state, before cleanup stops waiting for it.
RUN_LIMIT_MARGIN_S = 60.0


class AgentRunTracker:
    """
    Implements agentic.execution.runs.RunTracker. Process-lifetime: it knows the
    runs of this process, and opens a session per call.
    """

    def __init__(self, *, session_factory: Callable[[], AsyncSession]) -> None:
        self._session_factory = session_factory
        self._running: dict[str, set[asyncio.Timeout]] = {}
        self._ending: set[asyncio.Task[None]] = set()
        # Called when a run of a deleted conversation has ended.
        self.on_stopped: Callable[[], None] = lambda: None

    @asynccontextmanager
    async def track(
        self, *, thread_id: str, conversation_id: str, user_id: str, limit_s: float
    ) -> AsyncIterator[None]:
        """See RunTracker."""

        await self._start(
            thread_id=thread_id,
            conversation_id=conversation_id,
            user_id=user_id,
            limit_s=limit_s,
        )
        stop = asyncio.timeout(None)
        try:
            async with stop:
                self._running.setdefault(conversation_id, set()).add(stop)
                yield
        except TimeoutError:
            if stop.expired():
                raise ConversationDeletedError from None
            raise
        finally:
            running = self._running[conversation_id]
            running.discard(stop)
            if not running:
                del self._running[conversation_id]
            await self._end(thread_id, stopped=stop.expired())

    def cancel(self, conversation_id: str) -> int:
        """Stop this process's runs of the conversation; how many there were."""

        running = [stop for stop in self._running.get(conversation_id, ()) if stop.when() is None]
        for stop in running:
            stop.reschedule(asyncio.get_running_loop().time())
        return len(running)

    async def _start(
        self, *, thread_id: str, conversation_id: str, user_id: str, limit_s: float
    ) -> None:
        async with self._session_factory() as session:
            # Lock order: conversation, then the run.
            if not await ConversationRepository(session=session).lock_active(
                conversation_id=conversation_id
            ):
                self.on_stopped()
                raise ConversationDeletedError
            started = await AgentRunRepository(session=session).start(
                thread_id=thread_id,
                conversation_id=conversation_id,
                user_id=user_id,
                active_until=utcnow() + timedelta(seconds=limit_s + RUN_LIMIT_MARGIN_S),
            )
            if not started:
                raise ConversationDeletedError("This turn's saved state was deleted.")
            await session.commit()

    async def _end(self, thread_id: str, *, stopped: bool) -> None:
        """
        On a task of its own: a client that left keeps cancelling the request's.
        If it can't be written, cleanup waits for active_until instead.
        """

        async def write() -> None:
            try:
                async with self._session_factory() as session:
                    await AgentRunRepository(session=session).end(thread_id=thread_id, now=utcnow())
                    await session.commit()
            except Exception:
                logger.warning(
                    "Could not record that an agent run ended.",
                    extra={"operation": "agent_run_end", "thread_id": thread_id},
                    exc_info=True,
                )
            if stopped:
                self.on_stopped()

        task = asyncio.create_task(write())
        self._ending.add(task)
        task.add_done_callback(self._ending.discard)
        await asyncio.shield(task)
