"""
Agent runs (agent_runs) and the state LangGraph saved for them (checkpoints,
checkpoint_blobs, checkpoint_writes: created at runtime by its checkpointer,
so not among our models).

State is found by exact thread_id only. A thread with an agent_runs row belongs
to the conversation named there. One without (it ran before the table existed)
is matched through its request ID, and only when every record of that request
names the same single conversation and user.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, cast

from sqlalchemy import (
    ARRAY,
    CursorResult,
    String,
    and_,
    any_,
    case,
    column,
    delete,
    func,
    literal,
    null,
    select,
    table,
    text,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.models.agent_action import AgentAction
from adapters.persistence.sqlalchemy.models.agent_run import AgentRun
from adapters.persistence.sqlalchemy.repositories.base import BaseRepository
from adapters.persistence.sqlalchemy.repositories.upsert import upsert_insert
from core.constants import TOOL_RESULT_KEY
from core.enums import AgentActionStatusEnum

_STATE_TABLES = tuple(
    table(name, column("thread_id"))
    for name in ("checkpoints", "checkpoint_blobs", "checkpoint_writes")
)

# <request id>, or <request id>:guardrail-retry-<n> (AIOrchestrator).
_THREAD_ID = r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}(:guardrail-retry-[0-9]+)?$"

# Every run with a row or with saved state, and what is known about its
# conversation: active, deleted, missing, or unclear.
_SAVED_RUNS = """
with saved as (
  select thread_id from checkpoints union select thread_id from checkpoint_blobs
  union select thread_id from checkpoint_writes
), unrecorded as materialized (
  select s.thread_id, split_part(s.thread_id, ':', 1)::uuid as request_id
  from saved s
  where s.thread_id ~ :thread_id_pattern
    and not exists (select 1 from agent_runs r where r.thread_id = s.thread_id)
), links as (
  select u.thread_id, m.conversation_id, c.user_id
  from unrecorded u join messages m on m.request_id = u.request_id
  join conversations c on c.id = m.conversation_id
  union
  select u.thread_id, l.conversation_id, l.user_id
  from unrecorded u join compliance_log l on l.request_id = u.request_id
  where l.conversation_id is not null
), matched as (
  select thread_id, min(conversation_id) as conversation_id, min(user_id) as user_id
  from links group by thread_id
  having count(distinct conversation_id) = 1 and count(distinct user_id) = 1
), owned as (
  select r.thread_id, true as recorded, r.conversation_id, r.user_id, r.active_until,
         r.ended_at, r.state_deleted_at
  from agent_runs r
  union all
  select s.thread_id, false, m.conversation_id, m.user_id,
         coalesce(
           (select max((k.checkpoint->>'ts')::timestamptz) from checkpoints k
            where k.thread_id = s.thread_id),
           cast(:now as timestamptz)
         ) + cast(:run_limit as interval),
         null, null
  from saved s left join matched m on m.thread_id = s.thread_id
  where not exists (select 1 from agent_runs r where r.thread_id = s.thread_id)
)
select o.thread_id, o.recorded, o.conversation_id, o.user_id, o.active_until,
  o.ended_at, o.state_deleted_at,
  case when o.conversation_id is null then 'unclear'
       when c.id is null then 'missing'
       when c.user_id <> o.user_id then 'unclear'
       when c.deleted_at is not null then 'deleted'
       else 'active' end as conversation
from owned o left join conversations c on c.id = o.conversation_id
"""


@dataclass(frozen=True, slots=True)
class SavedRun:
    """A run, and whether its conversation is still there."""

    thread_id: str
    # False: no agent_runs row; the conversation comes from the match.
    recorded: bool
    conversation_id: str | None
    user_id: str | None
    active_until: datetime
    ended_at: datetime | None
    state_deleted_at: datetime | None
    # active | deleted | missing | unclear
    conversation: str

    @property
    def conversation_gone(self) -> bool:
        return self.conversation in ("deleted", "missing")


class AgentRunRepository(BaseRepository[AgentRun]):
    _model = AgentRun

    def __init__(self, *, session: AsyncSession) -> None:
        super().__init__(session=session)

    async def start(
        self, *, thread_id: str, conversation_id: str, user_id: str, active_until: datetime
    ) -> bool:
        """
        Record that the run may write state until active_until. False when the
        thread belongs to another conversation, or its state was deleted. The
        caller holds the conversation's lock and commits.
        """

        insert = upsert_insert(self._session, self._model).values(
            thread_id=thread_id,
            conversation_id=conversation_id,
            user_id=user_id,
            active_until=active_until,
        )
        new = insert.excluded.active_until
        statement = insert.on_conflict_do_update(
            index_elements=[self._model.thread_id],
            set_={
                "active_until": case(
                    (self._model.active_until > new, self._model.active_until), else_=new
                ),
                "ended_at": null(),
            },
            where=and_(
                self._model.conversation_id == conversation_id,
                self._model.state_deleted_at.is_(None),
            ),
        ).returning(self._model.thread_id)

        return (await self._session.execute(statement)).scalar_one_or_none() is not None

    async def end(self, *, thread_id: str, now: datetime) -> None:
        await self._session.execute(
            update(self._model)
            .where(self._model.thread_id == thread_id)
            .values(ended_at=now)
            .execution_options(synchronize_session=False)
        )

    async def list_saved(
        self,
        *,
        now: datetime,
        run_limit: timedelta,
        conversation_ids: Collection[str] | None = None,
        with_kept: bool = True,
    ) -> list[SavedRun]:
        """
        Runs with a row or with saved state; with conversation_ids, only theirs,
        and without with_kept, not those already recorded for a kept conversation.
        One without a row counts as running until run_limit after its last
        checkpoint.
        """

        parameters: dict[str, Any] = {
            "now": now,
            "run_limit": run_limit,
            "thread_id_pattern": _THREAD_ID,
        }
        scope = " where true"
        if not with_kept:
            scope += (
                " and not (o.recorded and o.state_deleted_at is null"
                " and c.id is not null and c.deleted_at is null)"
            )
        if conversation_ids is not None:
            scope += " and o.conversation_id = any(:conversation_ids)"
            parameters["conversation_ids"] = list(conversation_ids)

        rows = await self._session.execute(
            text(f"{_SAVED_RUNS}{scope} order by o.thread_id"), parameters
        )
        return [SavedRun(**row) for row in rows.mappings()]

    async def adopt(self, run: SavedRun) -> None:
        """Give a matched run its row, so it is handled like any other."""

        await self._session.execute(
            upsert_insert(self._session, self._model)
            .values(
                thread_id=run.thread_id,
                conversation_id=run.conversation_id,
                user_id=run.user_id,
                active_until=run.active_until,
            )
            .on_conflict_do_nothing()
        )

    async def lock(self, thread_id: str) -> AgentRun | None:
        """The row, locked. After the conversation, never before it."""

        result = await self._session.execute(
            select(self._model).where(self._model.thread_id == thread_id).with_for_update(),
            execution_options={"populate_existing": True},
        )
        return result.scalar_one_or_none()

    async def is_sending(self, thread_id: str, *, sending_since: datetime) -> bool:
        """Whether an approved message of this run may be on its way out now."""

        return bool(
            await self._session.scalar(
                select(func.count())
                .select_from(AgentAction)
                .where(
                    AgentAction.thread_id == thread_id,
                    AgentAction.status == AgentActionStatusEnum.EXECUTING,
                    AgentAction.result[TOOL_RESULT_KEY].as_string().is_(None),
                    AgentAction.updated_at >= sending_since,
                )
            )
        )

    async def count_state(self, thread_ids: Collection[str]) -> dict[str, int]:
        """Saved rows of these threads, per table."""

        return {
            state.name: int(
                await self._session.scalar(
                    select(func.count())
                    .select_from(state)
                    .where(state.c.thread_id == any_(literal(list(thread_ids), ARRAY(String))))
                )
                or 0
            )
            for state in _STATE_TABLES
        }

    async def delete_state(self, thread_id: str) -> int:
        """Delete the thread's saved state; how many rows that was."""

        deleted = 0
        for state in _STATE_TABLES:
            result = await self._session.execute(
                delete(state).where(state.c.thread_id == thread_id)
            )
            deleted += cast(CursorResult[Any], result).rowcount
        return deleted

    async def is_new_database(self) -> bool:
        """No conversation is or was here, and nothing is saved."""

        return bool(
            await self._session.scalar(
                text(
                    "select not (exists (select 1 from conversations)"
                    " or exists (select 1 from agent_runs)"
                    " or exists (select 1 from checkpoints)"
                    " or exists (select 1 from checkpoint_blobs)"
                    " or exists (select 1 from checkpoint_writes))"
                )
            )
        )
