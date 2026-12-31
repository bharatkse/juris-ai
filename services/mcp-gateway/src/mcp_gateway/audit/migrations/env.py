"""
Alembic environment of the audit tables. Runs as the database's owner, whose
address comes from MCP_GATEWAY_AUDIT_ADMIN_DATABASE_URL and which the running
gateway never gets.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any, cast

from alembic import context
from alembic.operations import ops
from alembic.runtime.migration import MigrationInfo
from sqlalchemy import Connection, func, select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from mcp_gateway.audit import privileges
from mcp_gateway.audit.tables import SCHEMA, audit_records, metadata

URL_VARIABLE = "MCP_GATEWAY_AUDIT_ADMIN_DATABASE_URL"


def _include_name(name: str | None, type_: str, _: Any) -> bool:
    """Only our schema: the database is shared with juris-api."""

    return name == SCHEMA if type_ == "schema" else True


def _add_privileges(_: Any, __: Any, directives: list[Any]) -> None:
    """Puts privileges.py into the revision that creates the tables."""

    for script in directives:
        if any(
            isinstance(op, ops.CreateTableOp) and op.table_name == audit_records.name
            for op in script.upgrade_ops.ops
        ):
            script.upgrade_ops.ops += [ops.ExecuteSQLOp(sql) for sql in privileges.UPGRADE]
            script.downgrade_ops.ops[:0] = [ops.ExecuteSQLOp(sql) for sql in privileges.DOWNGRADE]


def _record_count(connection: Connection) -> int:
    if connection.scalar(select(func.to_regclass(f"{SCHEMA}.{audit_records.name}"))) is None:
        return 0
    return connection.scalar(select(func.count()).select_from(audit_records)) or 0


def _run(connection: Connection) -> None:
    # Not created by a revision: the version table is in it.
    connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
    records = _record_count(connection)
    connection.commit()

    def refuse_to_lose_records(*, step: MigrationInfo, **_: Any) -> None:
        # Raised inside the transaction, so the downgrade is undone.
        if not step.is_upgrade and records:
            raise RuntimeError(f"Refused: a downgrade would lose {records} audit record(s).")

    context.configure(
        connection=connection,
        target_metadata=metadata,
        include_schemas=True,
        include_name=_include_name,
        version_table_schema=SCHEMA,
        compare_type=True,
        # Called with keywords, whatever its type says.
        on_version_apply=cast(Any, refuse_to_lose_records),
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
