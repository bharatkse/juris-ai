"""
The table of used approvals, next to the audit's and migrated with it.
Grants: audit/privileges.py.
"""

from __future__ import annotations

from sqlalchemy import CheckConstraint, Column, DateTime, Index, String, Table, text

from mcp_gateway.audit.tables import metadata

OPEN = "open"
USED = "used"
RELEASED = "released"

# One row per token that claimed an approval. Never the arguments, nor a hash
# of them: short ones could be guessed from it.
approval_uses = Table(
    "approval_uses",
    metadata,
    Column("token_id", String(255), primary_key=True),
    Column("approval_id", String(80), nullable=False),
    # Of the audit records of this call.
    Column("call_id", String(64), nullable=False),
    # "open": claimed, and maybe sent. It stays so if the gateway stops here.
    Column("state", String(16), nullable=False),
    Column("claimed_at", DateTime(timezone=True), nullable=False),
    Column("finished_at", DateTime(timezone=True)),
    CheckConstraint(f"state IN ('{OPEN}', '{USED}', '{RELEASED}')", name="ck_approval_uses_state"),
    # One approval, one send, however many tokens were issued for it.
    Index(
        "uq_approval_uses_unreleased",
        "approval_id",
        unique=True,
        postgresql_where=text(f"state <> '{RELEASED}'"),
    ),
    Index("ix_approval_uses_claimed_at", "claimed_at"),
)
