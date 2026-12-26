"""
Guard: tests run destructive SQL only against a disposable database.

On 2026-12-07 an e2e cleanup that deleted every compliance_log row ran
against the shared dev database (docs/debug/2026-12-07-compliance-log-
data-loss.md). Two layers keep that from happening again, both test-only:

- require_test_postgres(): the e2e and smoke suites refuse to start unless
  the app's engines connect to Postgres, on a database whose name is
  disposable (pytest.exit before any test runs).
- install_destructive_sql_guard(): a SQLAlchemy listener on the app's
  engines (tests/conftest.py) that refuses DELETE / TRUNCATE / DROP /
  ALTER TABLE ... DISABLE TRIGGER on a connection to any other database.
  It is never installed in the application itself.

A database is disposable when its name fully matches TEST_DATABASE_PATTERN
(environment; default ``.+_test``). The Makefile's test targets point
DB_NAME at ``<dev DB_NAME>_test``, created and migrated by
``make test-db`` (scripts/bash/setup_test_db.sh); CI's throwaway
database is named juris_ai_test.
"""

from __future__ import annotations

import os
import re
from typing import Any

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncEngine

PATTERN_ENV = "TEST_DATABASE_PATTERN"
DEFAULT_PATTERN = r".+_test"

# A statement that removes rows or schema, or switches off the audit log's
# immutability guard on its way to doing so.
DESTRUCTIVE_SQL = re.compile(
    r"^\s*(?:DELETE\b|TRUNCATE\b|DROP\b|ALTER\s+TABLE\b.*\bDISABLE\s+TRIGGER\b)",
    re.IGNORECASE | re.DOTALL,
)

_INSTALLED = "_juris_destructive_sql_guard"


class NonDisposableDatabaseError(RuntimeError):
    """A destructive test operation aimed at a database that isn't disposable."""


class NotPostgresError(RuntimeError):
    """A database suite started without a Postgres database."""


def disposable_pattern() -> str:
    return os.environ.get(PATTERN_ENV) or DEFAULT_PATTERN


def is_disposable(database: str | None) -> bool:
    return bool(database) and re.fullmatch(disposable_pattern(), database or "") is not None


def require_disposable_database(database: str | None, *, purpose: str) -> None:
    if not is_disposable(database):
        raise NonDisposableDatabaseError(
            f"Refusing {purpose}: database {database!r} isn't a disposable test "
            f"database (its name must match {PATTERN_ENV}={disposable_pattern()!r}). "
            "Run tests through the Makefile targets, which use the test database "
            "(`make test-db` creates it)."
        )


def require_test_postgres(engine: AsyncEngine | Engine, *, purpose: str) -> None:
    """
    Refuse unless ``engine`` is Postgres on a disposable database. It reads the
    engine, not DB_NAME: under the unit suite's settings DB_NAME looks fine
    while the engine is SQLite, and every test then fails on its own.
    """

    backend = engine.url.get_backend_name()
    if backend != "postgresql":
        raise NotPostgresError(
            f"Refusing {purpose}: it needs Postgres, but the app's engine is {backend}. "
            "The unit suite's dummy settings are in use: set TEST_READS_DOTENV=1, as the "
            "Makefile targets and integration-tests.yaml do (docs/testing.md)."
        )
    require_disposable_database(engine.url.database, purpose=purpose)


def install_destructive_sql_guard(engine: AsyncEngine | Engine) -> None:
    """Refuse destructive statements on ``engine`` unless its database is disposable."""

    sync_engine = engine.sync_engine if isinstance(engine, AsyncEngine) else engine
    if getattr(sync_engine, _INSTALLED, False):
        return

    def guard(
        conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool
    ) -> None:
        if DESTRUCTIVE_SQL.match(statement):
            require_disposable_database(
                conn.engine.url.database,
                purpose=f"destructive SQL ({' '.join(statement.split())[:60]!r})",
            )

    event.listen(sync_engine, "before_cursor_execute", guard)
    setattr(sync_engine, _INSTALLED, True)
