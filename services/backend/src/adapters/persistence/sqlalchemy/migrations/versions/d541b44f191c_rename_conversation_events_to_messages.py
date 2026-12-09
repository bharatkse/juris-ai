"""rename conversation_events to messages

Revision ID: d541b44f191c
Revises: c2a2be30963b
Create Date: 2026-12-09 17:00:00.000000

RN-C1 (docs/plans/rename-messages-plan.md §1.4, §2.3). Written by hand
under the one-time exception in that plan's decision 1: autogenerate
cannot express a rename and would emit drop_table + create_table, losing
every row. Drafted by Claude, reviewed and copied in by a person
(decision 11).

Catalog-only: every statement is ALTER ... RENAME. No row is rewritten or
copied, no constraint is dropped and re-created. Each statement takes an
ACCESS EXCLUSIVE lock briefly; lock_timeout makes the revision fail fast
(re-run it) instead of queueing every new query behind an in-flight chat
turn's transaction.

Renamed:
- table conversation_events -> messages; columns parent_event_id ->
  parent_message_id, event_metadata -> message_metadata
- pk_conversation_events -> pk_messages;
  uq_conversation_event_request_role -> uq_messages_request_role
- indexes ix_conversation_events_{conversation_id,request_id,
  parent_event_id} -> ix_messages_{conversation_id,request_id,
  parent_message_id}
- FKs on the table: fk_conversation_events_conversation_id_conversations
  -> fk_messages_conversation_id_conversations;
  fk_conversation_events_parent_event_id_conversation_events ->
  fk_messages_parent_message_id_messages
- agent_actions.conversation_event_id -> message_id, with its FK
  (fk_agent_actions_message_id_messages) and index
  (ix_agent_actions_message_id)
- user_memories.source_event_id -> source_message_id, with its FK
  (fk_user_memories_source_message_id_messages)
- compliance_log.conversation_event_id -> message_id (decision 4; a plain
  column, no FK or index; the immutability trigger fires on UPDATE and
  DELETE only and names no column)

There are no sequences: primary keys are prefixed strings.
downgrade() reverses every statement in the opposite order.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d541b44f191c"
down_revision: str | Sequence[str] | None = "c2a2be30963b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# (table, old, new), in upgrade order; downgrade walks them backwards.
_COLUMNS = (
    ("messages", "parent_event_id", "parent_message_id"),
    ("messages", "event_metadata", "message_metadata"),
    ("agent_actions", "conversation_event_id", "message_id"),
    ("user_memories", "source_event_id", "source_message_id"),
    ("compliance_log", "conversation_event_id", "message_id"),
)

_CONSTRAINTS = (
    ("messages", "pk_conversation_events", "pk_messages"),
    ("messages", "uq_conversation_event_request_role", "uq_messages_request_role"),
    (
        "messages",
        "fk_conversation_events_conversation_id_conversations",
        "fk_messages_conversation_id_conversations",
    ),
    (
        "messages",
        "fk_conversation_events_parent_event_id_conversation_events",
        "fk_messages_parent_message_id_messages",
    ),
    (
        "agent_actions",
        "fk_agent_actions_conversation_event_id_conversation_events",
        "fk_agent_actions_message_id_messages",
    ),
    (
        "user_memories",
        "fk_user_memories_source_event_id_conversation_events",
        "fk_user_memories_source_message_id_messages",
    ),
)

_INDEXES = (
    ("ix_conversation_events_conversation_id", "ix_messages_conversation_id"),
    ("ix_conversation_events_request_id", "ix_messages_request_id"),
    ("ix_conversation_events_parent_event_id", "ix_messages_parent_message_id"),
    ("ix_agent_actions_conversation_event_id", "ix_agent_actions_message_id"),
)


def _set_lock_timeout() -> None:
    # Transaction-local: ends with the migration's transaction.
    op.execute("SET LOCAL lock_timeout = '5s'")


def upgrade() -> None:
    """Rename conversation_events and everything named after it."""
    _set_lock_timeout()

    op.rename_table("conversation_events", "messages")

    for table, old, new in _COLUMNS:
        op.alter_column(table, old, new_column_name=new)

    for table, old, new in _CONSTRAINTS:
        op.execute(f'ALTER TABLE "{table}" RENAME CONSTRAINT "{old}" TO "{new}"')

    for old, new in _INDEXES:
        op.execute(f'ALTER INDEX "{old}" RENAME TO "{new}"')


def downgrade() -> None:
    """Restore the conversation_events names exactly."""
    _set_lock_timeout()

    for old, new in reversed(_INDEXES):
        op.execute(f'ALTER INDEX "{new}" RENAME TO "{old}"')

    for table, old, new in reversed(_CONSTRAINTS):
        op.execute(f'ALTER TABLE "{table}" RENAME CONSTRAINT "{new}" TO "{old}"')

    for table, old, new in reversed(_COLUMNS):
        op.alter_column(table, new, new_column_name=old)

    op.rename_table("messages", "conversation_events")
