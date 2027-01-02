"""
The tables of used approvals and of the send switches, next to the audit's and
migrated with them.
Grants: audit/privileges.py.
"""

from __future__ import annotations

from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, Index, String, Table, text

from mcp_gateway.audit.tables import metadata

OPEN = "open"
USED = "used"
# The vendor asked the user to confirm. Nothing has been sent.
WAITING = "waiting"
# The user allowed it: the confirming call is made, or was cut short.
CONFIRMING = "confirming"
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
    Column("confirmed_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)),
    CheckConstraint(
        f"state IN ('{OPEN}', '{WAITING}', '{CONFIRMING}', '{USED}', '{RELEASED}')",
        name="ck_approval_uses_state",
    ),
    # One approval, one send, however many tokens were issued for it.
    Index(
        "uq_approval_uses_unreleased",
        "approval_id",
        unique=True,
        postgresql_where=text(f"state <> '{RELEASED}'"),
    ),
    Index("ix_approval_uses_claimed_at", "claimed_at"),
)

# Whether writes may go out. One row for all of them (no server, no tool), and
# one for each server and tool that was ever switched. Any that says "blocked"
# is enough. Without the first row everything is blocked.
send_switches = Table(
    "send_switches",
    metadata,
    # "" for every server, or every tool.
    Column("server", String(64), primary_key=True),
    Column("tool", String(255), primary_key=True),
    Column("blocked", Boolean, nullable=False),
    Column("changed_at", DateTime(timezone=True), nullable=False),
    Column("changed_by", String(255), nullable=False),
    CheckConstraint("server <> '' OR tool = ''", name="ck_send_switches_scope"),
)
