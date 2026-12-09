"""
The system_settings migration goes up, down and up again, on a throwaway
database built from scratch by the whole migration chain. The database is
created and dropped by this test; nothing else is touched.
"""

from __future__ import annotations

import os
import subprocess
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from config.settings import get_settings

SERVER_ROOT = Path(__file__).resolve().parents[2]
# Upgrade to this revision, not head: later revisions move head on.
REVISION = "c2a2be30963b"
PREVIOUS = "ab6fe646f9c3"


def _alembic(database: str, *args: str) -> None:
    env = {**os.environ, "DB_NAME": database, "PYTHONPATH": str(SERVER_ROOT / "src")}
    subprocess.run(
        ["alembic", "-c", "alembic.ini", *args],
        cwd=SERVER_ROOT,
        env=env,
        check=True,
        capture_output=True,
        timeout=300,
    )


def _state(url: str) -> tuple[str, int]:
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            version = connection.execute(
                text("select version_num from alembic_version")
            ).scalar_one()
            tables = connection.execute(
                text(
                    "select count(*) from information_schema.tables "
                    "where table_name in ('system_settings', 'system_settings_audit')"
                )
            ).scalar_one()
    finally:
        engine.dispose()
    return version, tables


def test_the_system_settings_migration_round_trips() -> None:
    settings = get_settings()
    admin_url = settings.database_url  # the schema-owning role
    database = f"juris_migtest_{uuid.uuid4().hex[:10]}"
    server = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    test_url = admin_url.rsplit("/", 1)[0] + f"/{database}"

    with server.connect() as connection:
        connection.execute(text(f'create database "{database}"'))
    try:
        _alembic(database, "upgrade", REVISION)
        assert _state(test_url) == (REVISION, 2)

        _alembic(database, "downgrade", PREVIOUS)
        assert _state(test_url) == (PREVIOUS, 0)

        _alembic(database, "upgrade", REVISION)
        assert _state(test_url) == (REVISION, 2)
    finally:
        with server.connect() as connection:
            connection.execute(text(f'drop database if exists "{database}" with (force)'))
        server.dispose()


pytestmark = pytest.mark.smoke
