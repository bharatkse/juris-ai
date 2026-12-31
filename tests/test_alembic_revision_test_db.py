"""`make alembic-revision-test-db` works on a test database only, migrated first."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _make(database: str, *options: str) -> subprocess.CompletedProcess[str]:
    # No database can be reached from here, even if the check were gone.
    return subprocess.run(
        [
            "make",
            *options,
            "alembic-revision-test-db",
            "msg=x",
            f"TEST_DB_NAME={database}",
            "SERVER_DIR=/nonexistent",
            "POETRY=false",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@pytest.mark.parametrize(
    "database", ["juris_ai_db", "juris_ai_test_copy", "_test", "test", ""]
)
def test_any_other_database_is_refused(database: str) -> None:
    result = _make(database)

    assert result.returncode != 0
    assert "its name must end in _test" in result.stderr


def test_the_test_database_is_migrated_first() -> None:
    planned = _make("some_db_test", "-n").stdout

    assert 0 < planned.index("alembic upgrade head") < planned.index("alembic revision")
    assert planned.count("DB_NAME=some_db_test false run alembic") == 2
