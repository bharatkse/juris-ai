"""
Deletes conversations for good, CONVERSATION_PURGE_DAYS after their user deleted
them: messages, actions, approvals, library rows, title and summary.

Each conversation goes whole or not at all, in its own transaction, and only
once its agent state and run records are gone (AgentStateCleanup), none of its
messages is being sent, and it has no stored file. All of that, and that it is
still deleted, is checked again under its lock.

Each purge leaves one chained row in retention_records, in the same
transaction (retention_log.py): IDs, dates and counts. Without the keys for
that nothing is purged, and what is due shows as overdue.

Nothing is purged on a database until that was confirmed there
(`make conversation-purge-confirm`), for a period of that many days or more. A
new, empty database starts confirmed.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.observability.logger import get_logger
from adapters.observability.metrics import metrics
from adapters.persistence.sqlalchemy.advisory_lock import AdvisoryLock
from adapters.persistence.sqlalchemy.models.cleanup_confirmation import CleanupConfirmation
from adapters.persistence.sqlalchemy.repositories.agent_run import AgentRunRepository
from adapters.persistence.sqlalchemy.repositories.conversation_purge import (
    ConversationPurgeRepository,
    DeletedConversation,
)
from application.services.agent_state_cleanup import CLEANUP_NAME, CleanupRefusedError
from application.services.retention_log import RetentionLog
from core.enums import PurgeBlockerEnum, RetentionRecordKindEnum
from core.utils.datetime import utcnow

logger = get_logger(__name__)

PURGE_NAME = "conversation_purge"
# Conversations tried per cycle, so that a large backlog takes several.
PURGE_LIMIT = 100
# Due for longer than this is reported as stuck.
OVERDUE_DAYS = 7
# Overdue and waiting for nothing we know of: it failed (see the log), the
# backlog is long, or purging isn't confirmed.
NOT_BLOCKED = "not_blocked"
# A retention key is missing: nothing is purged, whatever else it waits for.
NO_KEY = "no_key"


@dataclass(frozen=True, slots=True)
class PurgePlan:
    """What a purge would do now."""

    days: int | None
    confirmed_days: int | None
    # Whether saved agent state is cleaned up here; it blocks a purge.
    state_cleanup_on: bool
    # Whether purges can be recorded; without that there are none.
    has_keys: bool = True
    deleted: tuple[DeletedConversation, ...] = ()

    @property
    def confirmed(self) -> bool:
        return (
            self.days is not None
            and self.confirmed_days is not None
            and self.days >= self.confirmed_days
        )

    @property
    def on(self) -> bool:
        return self.confirmed and self.has_keys

    @property
    def ready(self) -> list[DeletedConversation]:
        return [found for found in self.deleted if found.due and not found.blockers]

    @property
    def waiting(self) -> list[DeletedConversation]:
        return [found for found in self.deleted if found.due and found.blockers]

    @property
    def later(self) -> list[DeletedConversation]:
        return [found for found in self.deleted if not found.due]

    @property
    def overdue(self) -> list[DeletedConversation]:
        """Long due; without the keys, everything that is due."""

        return [
            found for found in self.deleted if found.overdue or (found.due and not self.has_keys)
        ]


class ConversationPurge:
    """
    Process-lifetime; opens a session per step. ``name`` and
    ``conversation_ids`` are for tests, which purge only what they created.
    """

    def __init__(
        self,
        *,
        session_factory: Callable[[], AsyncSession],
        lock: AdvisoryLock,
        days: int | None,
        sending_s: float,
        records: RetentionLog | None,
        name: str = PURGE_NAME,
        state_cleanup_name: str = CLEANUP_NAME,
        conversation_ids: Collection[str] | None = None,
        limit: int = PURGE_LIMIT,
    ) -> None:
        self._session_factory = session_factory
        self._lock = lock
        self._days = days
        self._sending_s = sending_s
        # None: a retention key is missing.
        self._records = records
        self._name = name
        self._state_cleanup_name = state_cleanup_name
        self._conversation_ids = conversation_ids
        self._limit = limit
        # Tried last, so that they never use up the limit before the others.
        self._failed: set[str] = set()

    async def confirm_new_database(self) -> None:
        """An empty database has nothing to look over first."""

        if self._days is None:
            return
        async with self._session_factory() as session:
            if await session.get(CleanupConfirmation, self._name) is not None:
                return
            if await AgentRunRepository(session=session).is_new_database():
                await session.merge(
                    CleanupConfirmation(
                        name=self._name, confirmed_by="new database", period_days=self._days
                    )
                )
                await session.commit()

    async def status(self) -> PurgePlan:
        """Whether purging is on here, without looking for conversations."""

        async with self._session_factory() as session:
            return await self._status(session)

    async def plan(self) -> PurgePlan:
        """Read only."""

        async with self._session_factory() as session:
            status = await self._status(session)
            return PurgePlan(
                days=status.days,
                confirmed_days=status.confirmed_days,
                state_cleanup_on=status.state_cleanup_on,
                has_keys=status.has_keys,
                deleted=tuple(await self._find(session, self._conversation_ids)),
            )

    async def promised_days(self) -> int | None:
        """
        The number of days a user can be told. None while purging is off or not
        confirmed, a retention key is missing, or the state cleanup isn't
        confirmed: most conversations would wait for it.
        """

        status = await self.status()
        return status.days if status.on and status.state_cleanup_on else None

    async def run(self) -> Counter[str]:
        """
        One cycle, if purging is on and no other process is at it. What was done:
        purged, failed.
        """

        plan = await self.plan()
        self._report_overdue(plan)
        if not plan.on:
            return Counter()
        async with self._lock.hold(self._name) as held:
            # Confirmed is read again: another process may just have changed it.
            if not held or not (await self.status()).on:
                return Counter()
            return await self._purge_all(plan.ready)

    async def confirm(self, *, shown: PurgePlan, confirmed_by: str) -> Counter[str]:
        """
        Confirm the period, then purge the first conversations in ``shown``; the
        API does the rest. Refused, with nothing changed, if what is ready is not
        the same any more.
        """

        async with self._lock.hold(self._name) as held:
            if not held:
                raise CleanupRefusedError("Another process is purging.")
            plan = await self.plan()
            if plan.days is None:
                raise CleanupRefusedError("Purging is off: CONVERSATION_PURGE_DAYS is empty.")
            if not plan.has_keys:
                raise CleanupRefusedError("A retention key is missing, so nothing is purged.")
            if plan.confirmed:
                raise CleanupRefusedError("This period was already confirmed.")
            if (plan.days, plan.ready) != (shown.days, shown.ready):
                raise CleanupRefusedError("What would be purged has changed. Look again.")

            async with self._session_factory() as session:
                await session.merge(
                    CleanupConfirmation(
                        name=self._name,
                        confirmed_by=confirmed_by,
                        confirmed_at=utcnow(),
                        period_days=plan.days,
                    )
                )
                await session.commit()
            return await self._purge_all(plan.ready)

    async def _status(self, session: AsyncSession) -> PurgePlan:
        confirmation = await session.get(CleanupConfirmation, self._name)
        return PurgePlan(
            days=self._days,
            confirmed_days=confirmation.period_days if confirmation else None,
            state_cleanup_on=await session.get(CleanupConfirmation, self._state_cleanup_name)
            is not None,
            has_keys=self._records is not None,
        )

    async def _find(
        self, session: AsyncSession, conversation_ids: Collection[str] | None
    ) -> list[DeletedConversation]:
        if self._days is None:
            return []
        return await ConversationPurgeRepository(session=session).list_deleted(
            days=self._days,
            overdue_days=OVERDUE_DAYS,
            sending_s=self._sending_s,
            conversation_ids=conversation_ids,
        )

    async def _purge_all(self, ready: list[DeletedConversation]) -> Counter[str]:
        done: Counter[str] = Counter()
        self._failed &= {found.id for found in ready}
        for found in sorted(ready, key=lambda found: found.id in self._failed)[: self._limit]:
            try:
                rows = await self._purge(found.id)
            except Exception:
                self._failed.add(found.id)
                done["failed"] += 1
                metrics.record_conversation_purge(result="failed")
                logger.exception(
                    "Purging a conversation failed; it is tried again later.",
                    extra={"operation": "conversation_purge", "conversation_id": found.id},
                )
                continue
            if rows is not None:
                self._failed.discard(found.id)
                done["purged"] += 1
                metrics.record_conversation_purge(result="purged")
                logger.info(
                    "Conversation purged.",
                    extra={
                        "operation": "conversation_purge",
                        "conversation_id": found.id,
                        "rows": rows,
                    },
                )
        return done

    async def _purge(self, conversation_id: str) -> dict[str, int] | None:
        """One conversation, in one transaction. None if it is to stay for now."""

        async with self._session_factory() as session:
            conversations = ConversationPurgeRepository(session=session)
            if not await conversations.lock(conversation_id):
                return None
            # Under the lock: restored since, a send, a file, saved state.
            found = await self._find(session, [conversation_id])
            if not found or not found[0].due or found[0].blockers:
                return None
            rows = await conversations.delete(conversation_id)
            assert self._records is not None  # run() and confirm() check it
            await self._records.append(
                session,
                kind=RetentionRecordKindEnum.CONVERSATION_PURGED,
                conversation_id=conversation_id,
                user_id=found[0].user_id,
                deleted_at=found[0].deleted_at,
                counts=rows,
            )
            await session.commit()
            return rows

    @staticmethod
    def _report_overdue(plan: PurgePlan) -> None:
        counts = Counter(
            reason for found in plan.overdue for reason in (found.blockers or (NOT_BLOCKED,))
        )
        if not plan.has_keys:
            counts = Counter({NO_KEY: len(plan.overdue)})
            if plan.overdue:
                logger.error(
                    "Deleted chats are due but not purged: a retention key is missing.",
                    extra={"operation": "conversation_purge", "conversations": len(plan.overdue)},
                )
        for reason in (*PurgeBlockerEnum, NOT_BLOCKED, NO_KEY):
            metrics.set_overdue_conversations(counts[reason], reason=str(reason))
