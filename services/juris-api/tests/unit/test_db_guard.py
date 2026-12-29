"""
tests/db_guard.py: destructive SQL in tests runs only against a disposable
database (docs/debug/2026-12-07-compliance-log-data-loss.md).

SQLite engines stand in for the app's: the guard reads the connection's
database name, which for SQLite is the file name.
"""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import create_async_engine

from adapters.persistence.sqlalchemy.session import admin_engine, engine
from tests.db_guard import (
    DESTRUCTIVE_SQL,
    PATTERN_ENV,
    NonDisposableDatabaseError,
    NotPostgresError,
    install_destructive_sql_guard,
    is_disposable,
    require_disposable_database,
    require_test_postgres,
)


@pytest.mark.parametrize(
    ("name", "disposable"),
    [
        ("juris_ai_test", True),
        ("juris_ai_db", False),
        ("juris_ai", False),
        ("juris_ai_test_backup", False),
        ("test", False),
        ("", False),
        (None, False),
    ],
)
def test_only_names_matching_the_pattern_are_disposable(name: str | None, disposable: bool) -> None:
    assert is_disposable(name) is disposable


def test_the_pattern_is_configurable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(PATTERN_ENV, r"ci_scratch_\d+")

    assert is_disposable("ci_scratch_7")
    assert not is_disposable("juris_ai_test")


def test_the_suites_refuse_a_database_that_is_not_postgres() -> None:
    # The unit suite's own engine: SQLite, though DB_NAME ends in _test.
    with pytest.raises(NotPostgresError, match="needs Postgres.*sqlite.*TEST_READS_DOTENV=1"):
        require_test_postgres(engine, purpose="the e2e suite")


@pytest.mark.parametrize(("database", "allowed"), [("juris_ai_test", True), ("juris_ai", False)])
def test_a_postgres_engine_still_needs_a_disposable_database(database: str, allowed: bool) -> None:
    postgres = create_async_engine(f"postgresql+asyncpg://user:pw@localhost/{database}")

    with nullcontext() if allowed else pytest.raises(NonDisposableDatabaseError, match=database):
        require_test_postgres(postgres, purpose="the e2e suite")


def test_the_suites_refuse_the_dev_database() -> None:
    with pytest.raises(NonDisposableDatabaseError, match="juris_ai"):
        require_disposable_database("juris_ai", purpose="the e2e suite")


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM compliance_log WHERE created_at < now()",
        "  delete from users",
        "TRUNCATE messages",
        "DROP TABLE roles",
        "ALTER TABLE compliance_log DISABLE TRIGGER compliance_log_immutable_guard_trigger",
    ],
)
def test_destructive_statements_are_recognised(statement: str) -> None:
    assert DESTRUCTIVE_SQL.match(statement)


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT * FROM compliance_log",
        "INSERT INTO compliance_log (id) VALUES (1)",
        "UPDATE users SET role = 'admin'",
        "ALTER TABLE compliance_log ENABLE TRIGGER x",
    ],
)
def test_other_statements_are_not(statement: str) -> None:
    assert not DESTRUCTIVE_SQL.match(statement)


def test_the_guard_refuses_a_delete_on_a_non_test_database(tmp_path: Path) -> None:
    guarded = create_engine(f"sqlite:///{tmp_path / 'juris_ai'}")
    install_destructive_sql_guard(guarded)
    with guarded.begin() as conn:
        conn.execute(text("CREATE TABLE t (id INTEGER)"))
        conn.execute(text("INSERT INTO t VALUES (1)"))

    with pytest.raises(NonDisposableDatabaseError, match="DELETE FROM t"), guarded.begin() as conn:
        conn.execute(text("DELETE FROM t"))

    with guarded.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM t")).scalar() == 1


def test_the_guard_allows_it_on_a_test_database(tmp_path: Path) -> None:
    guarded = create_engine(f"sqlite:///{tmp_path / 'juris_ai_test'}")
    install_destructive_sql_guard(guarded)
    with guarded.begin() as conn:
        conn.execute(text("CREATE TABLE t (id INTEGER)"))
        conn.execute(text("INSERT INTO t VALUES (1)"))
        conn.execute(text("DELETE FROM t"))
        assert conn.execute(text("SELECT count(*) FROM t")).scalar() == 0


@pytest.mark.asyncio
async def test_the_guard_works_on_async_engines(tmp_path: Path) -> None:
    guarded = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'juris_ai'}")
    install_destructive_sql_guard(guarded)

    async with guarded.begin() as conn:
        await conn.execute(text("CREATE TABLE t (id INTEGER)"))
    with pytest.raises(NonDisposableDatabaseError):
        async with guarded.begin() as conn:
            await conn.execute(text("TRUNCATE t"))
    await guarded.dispose()


def test_the_app_engines_carry_the_guard_in_every_test_run() -> None:
    # Installed by tests/conftest.py's pytest_configure.
    for app_engine in (engine, admin_engine):
        assert getattr(app_engine.sync_engine, "_juris_destructive_sql_guard", False)
