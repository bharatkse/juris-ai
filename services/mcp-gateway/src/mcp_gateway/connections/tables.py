"""
What is kept for connections, next to the audit's tables and migrated with them.
Grants: audit/privileges.py.

Every secret is sealed with a data key of its own, wrapped by the connection
key. Deleting a row deletes what it held.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from juris_crypto import KeyRing, Sealed, WrappedKey, seal, unseal
from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    Index,
    LargeBinary,
    SmallInteger,
    String,
    Table,
    UniqueConstraint,
)

from mcp_gateway.audit.tables import metadata

ACTIVE = "active"
# The vendor no longer accepts the token. Nothing of the account is left.
ENDED = "ended"


def _integration() -> Column[str]:
    """Its name (integration.py), such as "gmail"."""

    return Column("integration", String(64), nullable=False)


def _sealed(*, nullable: bool = False) -> tuple[Column[Any], ...]:
    return (
        Column("ciphertext", LargeBinary, nullable=nullable),
        Column("content_version", SmallInteger, nullable=nullable),
        Column("key_id", String(32), nullable=nullable),
        Column("wrapped_key", LargeBinary, nullable=nullable),
    )


# One per user and integration. A new connection is a new row with a new ID: what was approved
# for the old one doesn't go out through it.
vendor_connections = Table(
    "vendor_connections",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("user_id", String(255), nullable=False),
    _integration(),
    Column("state", String(16), nullable=False),
    # The vendor's own ID of the account.
    Column("subject", String(255)),
    Column("address", String(320)),
    Column("connected_at", DateTime(timezone=True), nullable=False),
    # The refresh token.
    *_sealed(nullable=True),
    CheckConstraint(
        f"(state = '{ACTIVE}' AND subject IS NOT NULL AND address IS NOT NULL"
        " AND ciphertext IS NOT NULL AND content_version IS NOT NULL"
        " AND key_id IS NOT NULL AND wrapped_key IS NOT NULL)"
        f" OR (state = '{ENDED}' AND subject IS NULL AND address IS NULL"
        " AND ciphertext IS NULL AND content_version IS NULL"
        " AND key_id IS NULL AND wrapped_key IS NULL)",
        name="ck_vendor_connections_state",
    ),
    UniqueConstraint("user_id", "integration", name="uq_vendor_connections_user_integration"),
)

# A sign-in that the vendor hasn't answered yet. Read by deleting it: used once.
connection_flows = Table(
    "connection_flows",
    metadata,
    Column("state_hash", LargeBinary, primary_key=True),
    Column("user_id", String(255), nullable=False),
    _integration(),
    # Of the secret in the cookie of the browser that started.
    Column("browser_hash", LargeBinary, nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    # The PKCE verifier and the nonce.
    *_sealed(),
    # A new start replaces the one before.
    UniqueConstraint("user_id", "integration", name="uq_connection_flows_user_integration"),
)

# The vendor's question about an approved message, until it is answered.
open_questions = Table(
    "open_questions",
    metadata,
    Column("approval_id", String(80), primary_key=True),
    Column("user_id", String(255), nullable=False),
    _integration(),
    Column("connection_id", String(64), nullable=False),
    # Of the claim that waits (approval_uses).
    Column("token_id", String(255), nullable=False),
    Column("server", String(64), nullable=False),
    Column("tool", String(255), nullable=False),
    Column("agent", String(255), nullable=False),
    Column("asked_at", DateTime(timezone=True), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    # The message, the vendor's state and the text it showed.
    *_sealed(),
    Index("ix_open_questions_user_id", "user_id"),
    Index("ix_open_questions_expires_at", "expires_at"),
)

# One row per request made to a vendor's server, or reserved for a send.
vendor_requests = Table(
    "vendor_requests",
    metadata,
    Column("id", String(80), primary_key=True),
    _integration(),
    Column("requested_at", DateTime(timezone=True), nullable=False),
    Index("ix_vendor_requests_requested_at", "requested_at"),
)

# What the vendor answered when a message wasn't clearly sent. For support only, and
# for 21 days: Google allows 30. Left out of database backups.
vendor_details = Table(
    "vendor_details",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("user_id", String(255), nullable=False),
    _integration(),
    # Of the audit records of the same call.
    Column("call_id", String(64), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    *_sealed(),
    Index("ix_vendor_details_user_id", "user_id"),
    Index("ix_vendor_details_created_at", "created_at"),
)

# Each table with something sealed, and what names the record in it.
SEALED_TABLES = (
    (vendor_connections, vendor_connections.c.id),
    (connection_flows, connection_flows.c.integration + ":" + connection_flows.c.user_id),
    (open_questions, open_questions.c.approval_id),
    (vendor_details, vendor_details.c.id),
)


def flow_id(integration: str, user_id: str) -> str:
    """Of a row in connection_flows, as in SEALED_TABLES."""

    return f"{integration}:{user_id}"


def sealed_columns(
    table: Table, record_id: str, text: str, *, user_id: str, integration: str, keys: KeyRing
) -> dict[str, Any]:
    """Opens only in this table, for this record, this user and this integration."""

    sealed = seal(
        text.encode(),
        record_id=f"{table.name}:{record_id}",
        context={"user_id": user_id, "integration": integration},
        kek=keys,
    )
    return {
        "ciphertext": sealed.ciphertext,
        "content_version": sealed.version,
        "key_id": sealed.key.key_id,
        "wrapped_key": sealed.key.wrapped,
    }


def open_columns(
    table: Table,
    record_id: str,
    row: Mapping[Any, Any],
    *,
    user_id: str,
    integration: str,
    keys: KeyRing,
) -> str:
    """Raises CryptoError."""

    return unseal(
        Sealed(
            ciphertext=row["ciphertext"],
            version=row["content_version"],
            key=WrappedKey(row["key_id"], row["wrapped_key"]),
        ),
        record_id=f"{table.name}:{record_id}",
        context={"user_id": user_id, "integration": integration},
        kek=keys,
    ).decode()
