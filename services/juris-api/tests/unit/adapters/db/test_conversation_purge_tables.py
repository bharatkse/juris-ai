"""
Every table with a reference into a conversation is one the purge deletes from,
or one whose link the database clears. A new table fails here before it can make
a conversation impossible to purge.
"""

from __future__ import annotations

import adapters.persistence.sqlalchemy.models  # noqa: F401 -- registers every table
from adapters.persistence.sqlalchemy.base import Base

PURGED = {"approvals", "agent_actions", "messages", "library", "conversations"}


def test_every_reference_into_a_conversation_is_handled() -> None:
    unhandled = {
        f"{table.name}.{key.parent.name}"
        for table in Base.metadata.tables.values()
        for key in table.foreign_keys
        if key.column.table.name in PURGED
        and table.name not in PURGED
        and key.ondelete != "SET NULL"
    }

    assert PURGED | {"user_memories"} <= set(Base.metadata.tables)
    assert unhandled == set()
