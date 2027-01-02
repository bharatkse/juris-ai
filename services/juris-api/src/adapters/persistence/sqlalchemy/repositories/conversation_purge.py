"""
Conversations their user deleted long enough ago to be deleted for good, and
that delete.

The database's clock decides whether their time has come.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

from sqlalchemy import CursorResult, delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.models.agent_action import AgentAction
from adapters.persistence.sqlalchemy.models.approval import Approval
from adapters.persistence.sqlalchemy.models.conversation import Conversation
from adapters.persistence.sqlalchemy.models.library import Library
from adapters.persistence.sqlalchemy.models.message import Message
from core.constants import TOOL_RESULT_KEY
from core.enums import PurgeBlockerEnum

# Every deleted conversation, whether its time has come, and what it waits for.
# Saved agent state is found like the state cleanup does: through agent_runs, or
# for a run from before that table through its request ID.
_DELETED = """
with gone as (
  select c.id, c.user_id, c.deleted_at,
         c.deleted_at + make_interval(days => cast(:days as int)) as due_at
  from conversations c
  where c.deleted_at is not null
    and (cast(:conversation_ids as varchar[]) is null
         or c.id = any(cast(:conversation_ids as varchar[])))
), saved as materialized (
  select thread_id, split_part(thread_id, ':', 1) as request_id from (
    select thread_id from checkpoints union select thread_id from checkpoint_blobs
    union select thread_id from checkpoint_writes
  ) s
), with_state as materialized (
  select r.conversation_id from saved s join agent_runs r on r.thread_id = s.thread_id
  union
  select m.conversation_id
  from gone g join messages m on m.conversation_id = g.id
  join saved s on s.request_id = cast(m.request_id as text)
)
select g.id, g.user_id, g.deleted_at, g.due_at,
  g.due_at <= now() as due,
  g.due_at <= now() - make_interval(days => cast(:overdue_days as int)) as overdue,
  (select count(*) from messages m where m.conversation_id = g.id) as messages,
  exists (select 1 from with_state w where w.conversation_id = g.id) as agent_state,
  exists (select 1 from agent_runs r where r.conversation_id = g.id) as run_record,
  exists (
    select 1 from messages m join agent_actions a on a.message_id = m.id
    where m.conversation_id = g.id and a.status = 'EXECUTING'
      and jsonb_extract_path_text(to_jsonb(a.result), cast(:tool_result_key as text)) is null
      and a.updated_at >= now() - make_interval(secs => cast(:sending_s as double precision))
  ) as sending,
  exists (
    select 1 from library l where l.conversation_id = g.id and l.storage_path is not null
  ) as stored_files
from gone g
order by g.deleted_at, g.id
"""


@dataclass(frozen=True, slots=True)
class DeletedConversation:
    id: str
    user_id: str
    deleted_at: datetime
    due_at: datetime
    due: bool
    # Due for longer than the overdue_days asked for.
    overdue: bool
    messages: int
    blockers: tuple[PurgeBlockerEnum, ...]


class ConversationPurgeRepository:
    def __init__(self, *, session: AsyncSession) -> None:
        self._session = session

    async def list_deleted(
        self,
        *,
        days: int,
        overdue_days: int,
        sending_s: float,
        conversation_ids: Collection[str] | None = None,
    ) -> list[DeletedConversation]:
        """Deleted conversations, oldest first; with conversation_ids, only those."""

        rows = await self._session.execute(
            text(_DELETED),
            {
                "days": days,
                "overdue_days": overdue_days,
                "sending_s": sending_s,
                "tool_result_key": TOOL_RESULT_KEY,
                "conversation_ids": None if conversation_ids is None else list(conversation_ids),
            },
        )
        return [
            DeletedConversation(
                id=row["id"],
                user_id=row["user_id"],
                deleted_at=row["deleted_at"],
                due_at=row["due_at"],
                due=row["due"],
                overdue=row["overdue"],
                messages=row["messages"],
                blockers=tuple(
                    blocker
                    for blocker, found in (
                        (PurgeBlockerEnum.AGENT_STATE, row["agent_state"]),
                        (
                            PurgeBlockerEnum.RUN_RECORD,
                            row["run_record"] and not row["agent_state"],
                        ),
                        (PurgeBlockerEnum.SENDING, row["sending"]),
                        (PurgeBlockerEnum.STORED_FILES, row["stored_files"]),
                    )
                    if found
                ),
            )
            for row in rows.mappings()
        ]

    async def lock(self, conversation_id: str) -> bool:
        """
        Lock the conversation against everything else that locks it. False if it
        is gone or someone else has it: the next purge finds it again.
        """

        # A lock further down the transaction must not hold up the other chats.
        await self._session.execute(text("set local lock_timeout = '5s'"))
        row = await self._session.scalar(
            select(Conversation.id)
            .where(Conversation.id == conversation_id)
            .with_for_update(skip_locked=True)
        )
        return row is not None

    async def delete(self, conversation_id: str) -> dict[str, int]:
        """
        Delete it with all that belongs to it, bottom up; how many rows that was
        per table. Memories stay, with their link to it cleared by the database.
        The caller holds its lock and commits.
        """

        messages = select(Message.id).where(Message.conversation_id == conversation_id)
        actions = select(AgentAction.id).where(AgentAction.message_id.in_(messages))
        deleted = {}
        for model, condition in (
            (Approval, Approval.agent_action_id.in_(actions)),
            (AgentAction, AgentAction.message_id.in_(messages)),
            (Message, Message.conversation_id == conversation_id),
            (Library, Library.conversation_id == conversation_id),
            (Conversation, Conversation.id == conversation_id),
        ):
            result = await self._session.execute(
                delete(model).where(condition).execution_options(synchronize_session=False)
            )
            deleted[model.__tablename__] = cast(CursorResult[Any], result).rowcount
        return deleted
