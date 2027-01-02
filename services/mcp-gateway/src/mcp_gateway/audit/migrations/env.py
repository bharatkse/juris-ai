"""
Alembic environment of the audit tables. Runs as the database's owner, whose
address comes from MCP_GATEWAY_AUDIT_ADMIN_DATABASE_URL and which the running
gateway never gets.
"""

from __future__ import annotations

import asyncio
import os
from datetime import timedelta
from typing import Any, cast

from alembic import context
from alembic.operations import ops
from alembic.runtime.migration import MigrationInfo
from sqlalchemy import Column, ColumnElement, Connection, Table, func, select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from mcp_gateway.audit import privileges
from mcp_gateway.audit.tables import SCHEMA, audit_records, metadata
from mcp_gateway.connections.tables import vendor_connections, vendor_details
from mcp_gateway.sends.tables import approval_uses, send_switches

# The revision that creates each table, and with it goes what the table holds.
_AUDIT_REVISION = "c0c6a91e61e2"
_APPROVALS_REVISION = "b13d959ab6ef"
_SWITCHES_REVISION = "db391a9c1345"
# How long an approval may be retried by default (HITL_SEND_WINDOW_HOURS).
_RETRY_WINDOW = timedelta(hours=24)

URL_VARIABLE = "MCP_GATEWAY_AUDIT_ADMIN_DATABASE_URL"


def _include_name(name: str | None, type_: str, _: Any) -> bool:
    """Only our schema: the database is shared with juris-api."""

    return name == SCHEMA if type_ == "schema" else True


def _adds(operations: list[Any], column: Column[Any]) -> bool:
    return any(
        isinstance(op, ops.AddColumnOp)
        and (op.table_name, op.column.name) == (column.table.name, column.name)
        for change in operations
        for op in getattr(change, "ops", [])
    )


def _add_privileges(_: Any, __: Any, directives: list[Any]) -> None:
    """Puts privileges.py into the revision that creates the tables."""

    for script in directives:
        created = {
            op.table_name for op in script.upgrade_ops.ops if isinstance(op, ops.CreateTableOp)
        }
        if audit_records.name in created:
            script.upgrade_ops.ops += [ops.ExecuteSQLOp(sql) for sql in privileges.UPGRADE]
            script.downgrade_ops.ops[:0] = [ops.ExecuteSQLOp(sql) for sql in privileges.DOWNGRADE]
        if approval_uses.name in created:
            script.upgrade_ops.ops += [ops.ExecuteSQLOp(sql) for sql in privileges.SENDS_UPGRADE]
        if vendor_connections.name in created:
            script.upgrade_ops.ops += [
                ops.ExecuteSQLOp(sql)
                for sql in (*privileges.CLAIM_STATES_UPGRADE, *privileges.CONNECTIONS_UPGRADE)
            ]
            script.downgrade_ops.ops[:0] = [
                ops.ExecuteSQLOp(sql) for sql in privileges.CLAIM_STATES_DOWNGRADE
            ]
        if vendor_details.name not in created and _adds(
            script.upgrade_ops.ops, vendor_details.c.integration
        ):
            script.upgrade_ops.ops += [
                ops.ExecuteSQLOp(sql) for sql in privileges.INTEGRATION_UPGRADE
            ]
        if send_switches.name in created:
            script.upgrade_ops.ops += [ops.ExecuteSQLOp(sql) for sql in privileges.SWITCHES_UPGRADE]


def _count(connection: Connection, table: Table, *where: ColumnElement[bool]) -> int:
    if connection.scalar(select(func.to_regclass(f"{SCHEMA}.{table.name}"))) is None:
        return 0
    return connection.scalar(select(func.count()).select_from(table).where(*where)) or 0


def _run(connection: Connection) -> None:
    # Not created by a revision: the version table is in it.
    connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
    records = _count(connection, audit_records)
    uses = _count(
        connection, approval_uses, approval_uses.c.claimed_at > func.now() - _RETRY_WINDOW
    )
    blocks = _count(connection, send_switches, send_switches.c.blocked)
    connections = _count(connection, vendor_connections)
    connection.commit()

    def refuse_to_lose_data(*, step: MigrationInfo, **_: Any) -> None:
        # Raised inside the transaction, so the downgrade is undone.
        if step.is_upgrade:
            return
        if step.up_revision_id == _AUDIT_REVISION:
            if records:
                raise RuntimeError(f"Refused: a downgrade would lose {records} audit record(s).")
        elif step.up_revision_id == _APPROVALS_REVISION:
            if uses:
                raise RuntimeError(
                    f"Refused: {uses} approval(s) used in the last 24 hours would be forgotten,"
                    " and could send again."
                )
        elif step.up_revision_id != _SWITCHES_REVISION:
            if connections:
                raise RuntimeError(
                    f"Refused: {connections} connection(s) of users exist, and the vendors would"
                    " keep them. Delete them first: python -m mcp_gateway.connections"
                    " forget-all --confirm."
                )
        elif blocks:
            raise RuntimeError(
                f"Refused: {blocks} send switch(es) are off, and what they stop could be"
                " sent again. Allow those sends first if that is meant."
            )

    context.configure(
        connection=connection,
        target_metadata=metadata,
        include_schemas=True,
        include_name=_include_name,
        version_table_schema=SCHEMA,
        compare_type=True,
        # Called with keywords, whatever its type says.
        on_version_apply=cast(Any, refuse_to_lose_data),
        process_revision_directives=_add_privileges,
    )
    with context.begin_transaction():
        context.run_migrations()


async def _online() -> None:
    url = os.environ.get(URL_VARIABLE)
    if not url:
        raise SystemExit(f"{URL_VARIABLE} is not set: the database owner's address.")
    engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run)
            await connection.commit()
    finally:
        await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline migrations are not supported.")
asyncio.run(_online())
