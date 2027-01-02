"""
The send limits, counted in send_slots.

A slot is taken in the transaction that claims a send, so it exists before
anything goes out. It is given back only once it is certain that nothing did; a
send with an unknown outcome, or a crash after the claim, keeps it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.models.send_slot import SendSlot
from core.enums import NotSentReasonEnum

# Of pg_advisory_xact_lock: "jurisend", any constant no one else uses.
_SLOT_LOCK = int.from_bytes(b"jurisend", "big")

_LOCK_TIMEOUT = "5s"

HOUR = timedelta(hours=1)
DAY = timedelta(hours=24)

# Rows older than this go with the next slot taken. Longer than the longest
# limit window (24 hours) and than any HITL_SEND_WINDOW_HOURS (at most 7 days).
KEPT_FOR = timedelta(days=8)


@dataclass(frozen=True, slots=True)
class SendLimits:
    user_per_hour: int
    user_per_day: int
    global_per_day: int


@dataclass(frozen=True, slots=True)
class LimitReached:
    reason: NotSentReasonEnum
    # When a slot comes free; None when the limit is 0.
    retry_at: datetime | None


class SendSlotRepository:
    def __init__(self, *, session: AsyncSession) -> None:
        self._session = session

    async def take(
        self, *, agent_action_id: str, user_id: str, limits: SendLimits
    ) -> LimitReached | None:
        """
        Take a slot for this action's send, or say which limit is reached.

        In a savepoint: if the count can't be read, that raises, and the
        caller's transaction can still record the refusal. Waits for other
        sends being counted, so of two that want the last slot one gets it;
        the lock is held until the caller's transaction ends, so take it last
        and commit at once.
        """

        async with self._session.begin_nested():
            await self._session.execute(text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
            await self._session.execute(select(func.pg_advisory_xact_lock(_SLOT_LOCK)))
            # Not now(), which is from before the wait for the lock.
            now: datetime = (
                await self._session.execute(select(func.clock_timestamp()))
            ).scalar_one()

            await self._session.execute(
                delete(SendSlot).where(
                    SendSlot.taken_at < now - KEPT_FOR,
                    SendSlot.agent_action_id != agent_action_id,
                )
            )

            reached: list[LimitReached] = []
            for user, limit, window, reason in (
                (user_id, limits.user_per_hour, HOUR, NotSentReasonEnum.USER_HOUR_LIMIT),
                (user_id, limits.user_per_day, DAY, NotSentReasonEnum.USER_DAY_LIMIT),
                (None, limits.global_per_day, DAY, NotSentReasonEnum.GLOBAL_DAY_LIMIT),
            ):
                found = await self._reached(
                    agent_action_id=agent_action_id,
                    user_id=user,
                    limit=limit,
                    window=window,
                    now=now,
                    reason=reason,
                )
                if found is not None:
                    reached.append(found)
            if reached:
                # The one that lasts longest: before it ends, a retry would fail.
                return max(
                    reached,
                    key=lambda found: (found.retry_at is None, found.retry_at or now),
                )

            await self._session.execute(
                insert(SendSlot)
                .values(agent_action_id=agent_action_id, user_id=user_id, taken_at=now)
                # Left from an earlier try of this message that could not give it back.
                .on_conflict_do_update(
                    index_elements=[SendSlot.agent_action_id], set_={"taken_at": now}
                )
            )
            return None

    async def _reached(
        self,
        *,
        agent_action_id: str,
        user_id: str | None,
        limit: int,
        window: timedelta,
        now: datetime,
        reason: NotSentReasonEnum,
    ) -> LimitReached | None:
        """Whether ``limit`` slots of this user (None: of everyone) are taken."""

        if limit == 0:
            return LimitReached(reason=reason, retry_at=None)

        # The limit-th newest slot: once it is older than the window, one is free.
        blocking = (
            select(SendSlot.taken_at)
            .where(
                SendSlot.taken_at > now - window,
                SendSlot.agent_action_id != agent_action_id,
            )
            .order_by(SendSlot.taken_at.desc())
            .offset(limit - 1)
            .limit(1)
        )
        if user_id is not None:
            blocking = blocking.where(SendSlot.user_id == user_id)

        taken_at = (await self._session.execute(blocking)).scalar_one_or_none()
        if taken_at is None:
            return None
        return LimitReached(reason=reason, retry_at=taken_at + window)

    async def give_back(self, agent_action_id: str) -> None:
        """Only when it is proven that this action's message did not go out."""

        await self._session.execute(
            delete(SendSlot).where(SendSlot.agent_action_id == agent_action_id)
        )
