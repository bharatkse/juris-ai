"""
Alembic environment configuration.

This module configures Alembic to use the application's Settings object as the
single source of truth for the database connection.
"""

from __future__ import annotations

import re
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from alembic.autogenerate import comparators
from alembic.operations import ops
from sqlalchemy import CheckConstraint, engine_from_config, pool, text

import adapters.persistence.sqlalchemy.migrations.enum_labels  # noqa: F401
import adapters.persistence.sqlalchemy.models  # noqa: F401
from adapters.persistence.sqlalchemy.base import Base
from config.settings import get_settings

settings = get_settings()

# ------------------------------------------------------------------------------
# Ensure project root is importable
# ------------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[2]

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# ------------------------------------------------------------------------------
# Alembic configuration
# ------------------------------------------------------------------------------

config = context.config

if config.config_file_name:
    fileConfig(config.config_file_name)

# Use application configuration instead of alembic.ini
config.set_main_option("sqlalchemy.url", settings.database_url)

# Metadata used for autogenerate
target_metadata = Base.metadata


# Tables created at runtime by LangGraph's AsyncPostgresSaver.setup(), not by
# our models. Without this, autogenerate proposes dropping them (and with them
# every paused HITL conversation).
_EXTERNALLY_MANAGED_TABLES = frozenset(
    {"checkpoints", "checkpoint_writes", "checkpoint_blobs", "checkpoint_migrations"}
)


def include_object(object_, name, type_, reflected, compare_to):
    """Keep externally managed tables (and their indexes) out of autogenerate."""

    table_name = (
        name if type_ == "table" else getattr(getattr(object_, "table", None), "name", None)
    )
    return not (reflected and table_name in _EXTERNALLY_MANAGED_TABLES)


def _allowed_values(sql) -> list[str]:
    return sorted(re.findall(r"'([^']*)'", str(sql)))


@comparators.dispatch_for("table")
def compare_check_values(
    autogen_context, modify_table_ops, schema, table_name, conn_table, metadata_table
):
    """
    Replace a CHECK whose allowed values changed ("status IN (...)"), which
    autogenerate doesn't detect. By its quoted values: Postgres rewrites the
    rest of the expression. A new or removed CHECK is still not detected.
    """

    if conn_table is None or metadata_table is None:
        return
    stored = {
        check["name"]: check["sqltext"]
        for check in autogen_context.inspector.get_check_constraints(table_name, schema=schema)
    }
    for check in metadata_table.constraints:
        if not isinstance(check, CheckConstraint) or check.name not in stored:
            continue
        if _allowed_values(check.sqltext) == _allowed_values(stored[check.name]):
            continue
        old = CheckConstraint(text(stored[check.name]), name=check.name)
        conn_table.append_constraint(old)
        modify_table_ops.ops += [
            ops.DropConstraintOp.from_constraint(old),
            ops.AddConstraintOp.from_constraint(check),
        ]


def get_engine():
    """Create SQLAlchemy engine for Alembic."""

    return engine_from_config(
        config.get_section(config.config_ini_section),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )


def run_migrations_offline() -> None:
    """Run migrations without creating a database connection."""

    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        include_object=include_object,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations using a live database connection."""

    engine = get_engine()

    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            include_object=include_object,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
