"""
The audit tables, in a schema of their own. Revisions are generated from
them; privileges.py holds the grants and triggers.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    SmallInteger,
    String,
    Table,
)

SCHEMA = "mcp_gateway"

metadata = MetaData(schema=SCHEMA)

# Only ever added to: every row is covered by the chain (records.py,
# chained_fields).
audit_records = Table(
    "audit_records",
    metadata,
    Column("id", String(80), primary_key=True),
    # Counts up by one: a gap is a missing record.
    Column("sequence", BigInteger, nullable=False, unique=True, autoincrement=False),
    Column("kind", String(16), nullable=False),
    Column("call_id", String(64), nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("received_at", DateTime(timezone=True), nullable=False),
    Column("recorded_at", DateTime(timezone=True), nullable=False),
    Column("user_id", String(255), nullable=False),
    Column("role", String(255)),
    Column("agent", String(255)),
    Column("token_id", String(255)),
    Column("server", String(64)),
    Column("tool", String(255)),
    Column("outcome", String(16)),
    Column("reason", String(64)),
    Column("rule", String(255)),
    Column("latency_ms", Integer),
    Column("ciphertext", LargeBinary),
    Column("content_version", SmallInteger),
    Column("content_dropped", Boolean, nullable=False),
    Column("chain_key_id", String(32), nullable=False),
    Column("previous_mac", LargeBinary, nullable=False),
    Column("mac", LargeBinary, nullable=False),
    CheckConstraint(
        "(ciphertext IS NULL) = (content_version IS NULL)"
        " AND NOT (content_dropped AND ciphertext IS NOT NULL)",
        name="ck_audit_records_content",
    ),
    Index("ix_audit_records_call_id", "call_id"),
    Index("ix_audit_records_received_at", "received_at"),
    Index("ix_audit_records_user_id_occurred_at", "user_id", "occurred_at"),
)

# Changed by rotation, emptied by erasing. Without its row a record's content
# can't be read any more.
audit_record_keys = Table(
    "audit_record_keys",
    metadata,
    Column("record_id", ForeignKey(audit_records.c.id), primary_key=True),
    Column("key_id", String(32), nullable=False),
    Column("wrapped_key", LargeBinary, nullable=False),
    Index("ix_audit_record_keys_key_id", "key_id"),
)

audit_record_index = Table(
    "audit_record_index",
    metadata,
    Column("record_id", ForeignKey(audit_records.c.id), primary_key=True),
    Column("field", String(64), primary_key=True),
    Column("digest", LargeBinary, primary_key=True),
    Column("key_id", String(32), nullable=False),
    Index("ix_audit_record_index_digest", "digest"),
    Index("ix_audit_record_index_key_id", "key_id"),
)
