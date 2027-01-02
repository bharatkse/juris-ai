"""
Deletes the saved agent state (LangGraph checkpoints) of deleted conversations.

Two passes per run, each in its own transaction:

1. Once the conversation is deleted or missing and the run has ended, or its
   time limit has passed, and no message of it is being sent: delete the state,
   and note when on the run's row.
2. Later than the run's time limit: if nothing was written since, delete the
   row. If something was (a stalled worker), delete that and check again next time.

So it can stop anywhere and be repeated. Only a run whose conversation is known
is touched (AgentRunRepository); anything unclear is counted and left.

Nothing is deleted on a database until its first run is confirmed there
(`make agent-state-cleanup-confirm`). A new, empty database starts confirmed.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.observability.logger import get_logger
from adapters.observability.metrics import metrics
from adapters.persistence.sqlalchemy.advisory_lock import AdvisoryLock
from adapters.persistence.sqlalchemy.models.cleanup_confirmation import CleanupConfirmation
from adapters.persistence.sqlalchemy.repositories.agent_run import AgentRunRepository, SavedRun
from adapters.persistence.sqlalchemy.repositories.conversation import ConversationRepository
from application.services.approval_state import ApprovalTimeLimits
from application.services.conversation_deletion import cancel_unsent
from core.utils.datetime import utcnow

if TYPE_CHECKING:
    from application.services.conversation_purge import ConversationPurge

logger = get_logger(__name__)

CLEANUP_NAME = "agent_state"
CLEANUP_INTERVAL_S = 600.0
# When another process was at it: it may have looked before the delete that woke
# this one, so this one looks again soon.
BUSY_RETRY_S = 5.0


class CleanupRefusedError(Exception):
    """The first run can't go ahead; nothing was deleted."""


@dataclass(frozen=True, slots=True)
class CleanupPlan:
    """What a cleanup would do now."""

    confirmed: bool
    # Conversation deleted or missing.
    delete: tuple[SavedRun, ...] = ()
    # The same, but still running or sending: a later pass takes them.
    wait: tuple[SavedRun, ...] = ()
    # State deleted already; waiting for the second check.
    recheck: tuple[SavedRun, ...] = ()
    # Conversation still there.
    keep: tuple[SavedRun, ...] = ()
    # No proof of which conversation they belong to. Never deleted.
    unclear: tuple[SavedRun, ...] = ()
    # Saved rows of the runs in `delete`, per table.
    rows: dict[str, int] = field(default_factory=dict)


class AgentStateCleanup:
    """
    Process-lifetime; opens a session per step. ``name`` is the confirmation it
    needs, and ``conversation_ids`` limits it to those conversations (both for
    tests, which delete only what they created).
    """

    def __init__(
        self,
        *,
        session_factory: Callable[[], AsyncSession],
        lock: AdvisoryLock,
        run_limit_s: float,
        name: str = CLEANUP_NAME,
        conversation_ids: Collection[str] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._lock = lock
        self._run_limit = timedelta(seconds=run_limit_s)
        self._name = name
        self._conversation_ids = conversation_ids

    async def is_confirmed(self) -> bool:
        async with self._session_factory() as session:
            return await session.get(CleanupConfirmation, self._name) is not None

    async def confirm_new_database(self) -> None:
        """An empty database has nothing to look over first."""

        async with self._session_factory() as session:
            if await session.get(CleanupConfirmation, self._name) is not None:
                return
            if await AgentRunRepository(session=session).is_new_database():
                await session.merge(
                    CleanupConfirmation(name=self._name, confirmed_by="new database")
                )
                await session.commit()

    async def plan(self, *, with_kept: bool = True) -> CleanupPlan:
        """Read only. with_kept=False leaves out kept runs that have a row."""

        now = utcnow()
        sending_since = ApprovalTimeLimits.at(datetime.now(UTC)).sending_since
        sorted_runs: dict[str, list[SavedRun]] = {
            "delete": [],
            "wait": [],
            "recheck": [],
            "keep": [],
            "unclear": [],
        }
        async with self._session_factory() as session:
            confirmed = await session.get(CleanupConfirmation, self._name) is not None
            runs = AgentRunRepository(session=session)
            for run in await runs.list_saved(
                now=now,
                run_limit=self._run_limit,
                conversation_ids=self._conversation_ids,
                with_kept=with_kept,
            ):
                if run.conversation == "unclear":
                    kind = "unclear"
                elif run.state_deleted_at is not None:
                    kind = "recheck"
                elif not run.conversation_gone:
                    kind = "keep"
                elif (run.ended_at is None and run.active_until >= now) or await runs.is_sending(
                    run.thread_id, sending_since=sending_since
                ):
                    kind = "wait"
                else:
                    kind = "delete"
                sorted_runs[kind].append(run)
            rows = await runs.count_state([run.thread_id for run in sorted_runs["delete"]])

        return CleanupPlan(
            confirmed=confirmed,
            rows=rows,
            **{kind: tuple(found) for kind, found in sorted_runs.items()},
        )

    async def run(self) -> Counter[str] | None:
        """
        One cleanup, if confirmed. What was done: deleted, late_write, finished,
        failed. None: another process is at it, so nothing was looked at.
        """

        async with self._lock.hold(self._name) as held:
            if not held:
                return None
            if not await self.is_confirmed():
                return Counter()
            return await self._run(await self.plan(with_kept=False))

    async def confirm(self, *, shown: CleanupPlan, confirmed_by: str) -> Counter[str]:
        """
        The first run on this database, for exactly the runs in ``shown``, then
        automatic cleanup from here on. Refused if they are not the same any more.
        """

        async with self._lock.hold(self._name) as held:
            if not held:
                raise CleanupRefusedError("Another process is cleaning up.")
            plan = await self.plan()
            if plan.confirmed:
                raise CleanupRefusedError("The first run was already confirmed.")
            if (plan.delete, plan.rows) != (shown.delete, shown.rows):
                raise CleanupRefusedError("What would be deleted has changed. Look again.")

            done = await self._run(plan)
            if done["failed"]:
                raise CleanupRefusedError(
                    f"{done['failed']} runs failed ({done['deleted']} were deleted). "
                    "Not confirmed; see the log, then run it again."
                )
            async with self._session_factory() as session:
                session.add(CleanupConfirmation(name=self._name, confirmed_by=confirmed_by))
                await session.commit()
            return done

    async def _run(self, plan: CleanupPlan) -> Counter[str]:
        # Old runs get a row first, those of kept conversations too: from then
        # on they are found without a match.
        async with self._session_factory() as session:
            for run in (*plan.delete, *plan.wait, *plan.keep):
                if not run.recorded:
                    await AgentRunRepository(session=session).adopt(run)
            await session.commit()

        done: Counter[str] = Counter()
        # The second check first, so it is never right after the first pass.
        for step, runs in ((self._recheck, plan.recheck), (self._delete, plan.delete)):
            for run in runs:
                try:
                    result = await step(run)
                except Exception:
                    result = "failed"
                    logger.exception(
                        "Deleting a run's saved state failed; it is tried again later.",
                        extra={"operation": "agent_state_cleanup", "thread_id": run.thread_id},
                    )
                if result is not None:
                    done[result] += 1
                    metrics.record_agent_state_cleanup(result=result)

        if done or plan.unclear:
            logger.info(
                "Agent state cleanup.",
                extra={
                    "operation": "agent_state_cleanup",
                    "waiting": len(plan.wait),
                    "unclear": len(plan.unclear),
                    **done,
                },
            )
        return done

    async def _delete(self, run: SavedRun) -> str | None:
        """First pass. Everything is checked again under the locks."""

        assert run.conversation_id is not None
        async with self._session_factory() as session:
            # Lock order: conversation (with its approvals), then the run.
            if await self._is_active(session, run.conversation_id):
                return None
            await cancel_unsent(session=session, conversation_id=run.conversation_id)

            runs = AgentRunRepository(session=session)
            row = await runs.lock(run.thread_id)
            now = utcnow()
            if (
                row is None
                or row.conversation_id != run.conversation_id
                or row.state_deleted_at is not None
                or (row.ended_at is None and row.active_until >= now)
                or await runs.is_sending(
                    run.thread_id,
                    sending_since=ApprovalTimeLimits.at(datetime.now(UTC)).sending_since,
                )
            ):
                return None

            await runs.delete_state(run.thread_id)
            row.state_deleted_at = now
            await session.commit()
            return "deleted"

    async def _recheck(self, run: SavedRun) -> str | None:
        """Second pass: only once the run can't be writing any more."""

        assert run.conversation_id is not None
        async with self._session_factory() as session:
            active = await self._is_active(session, run.conversation_id)
            runs = AgentRunRepository(session=session)
            row = await runs.lock(run.thread_id)
            now = utcnow()
            if row is None or row.state_deleted_at is None or row.active_until >= now:
                return None

            if any((await runs.count_state([run.thread_id])).values()):
                if active:
                    # Restored since: whatever is there now stays.
                    return None
                await runs.delete_state(run.thread_id)
                row.state_deleted_at = now
                await session.commit()
                return "late_write"

            await session.delete(row)
            await session.commit()
            return "finished"

    @staticmethod
    async def _is_active(session: AsyncSession, conversation_id: str) -> bool:
        return await ConversationRepository(session=session).lock_active(
            conversation_id=conversation_id
        )


class AgentStateCleaner:
    """
    Runs the cleanup at startup, every CLEANUP_INTERVAL_S, and when woken, or
    BUSY_RETRY_S later if another process was at it. After it, the purge of
    conversations deleted long ago, every CLEANUP_INTERVAL_S.
    """

    def __init__(
        self,
        *,
        cleanup: AgentStateCleanup,
        purge: ConversationPurge,
        interval_s: float = CLEANUP_INTERVAL_S,
        busy_retry_s: float = BUSY_RETRY_S,
    ) -> None:
        self._cleanup = cleanup
        self._purge = purge
        self._interval_s = interval_s
        self._busy_retry_s = busy_retry_s
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def wake(self) -> None:
        self._wake.set()

    async def start(self) -> None:
        # Before the first conversation can be created.
        try:
            await self._purge.confirm_new_database()
            await self._cleanup.confirm_new_database()
            if not await self._cleanup.is_confirmed():
                logger.warning(
                    "Saved agent state of deleted conversations is not cleaned up on this "
                    "database yet. Look at what would be deleted with: make agent-state-cleanup",
                    extra={"operation": "startup"},
                )
            purge = await self._purge.status()
            if purge.days is not None and not purge.on:
                logger.warning(
                    "Deleted conversations are not purged on this database: %s. Look at "
                    "what would be purged with: make conversation-purge",
                    "a retention key is missing"
                    if not purge.has_keys
                    else "not confirmed yet"
                    if purge.confirmed_days is None
                    else "the period is shorter than the one confirmed",
                    extra={
                        "operation": "startup",
                        "period_days": purge.days,
                        "confirmed_days": purge.confirmed_days,
                    },
                )
        except Exception:
            logger.exception("Checking the agent state cleanup failed; it is tried again later.")
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _loop(self) -> None:
        next_purge = 0.0
        while True:
            self._wake.clear()
            busy = False
            try:
                busy = await self._cleanup.run() is None
            except Exception:
                metrics.record_agent_state_cleanup(result="failed")
                logger.exception("Agent state cleanup failed; it is tried again later.")
            # Not each time it is woken: nothing gets due by a delete.
            if time.monotonic() >= next_purge:
                next_purge = time.monotonic() + self._interval_s
                try:
                    await self._purge.run()
                except Exception:
                    metrics.record_conversation_purge(result="failed")
                    logger.exception("Purging conversations failed; it is tried again later.")
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(self._busy_retry_s if busy else self._interval_s):
                    await self._wake.wait()
