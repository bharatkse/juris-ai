from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from audit_database import PostgresServer, postgres_server
from harness import AuditDatabase, Gateway, running_gateway, use_audit_database


@pytest.fixture(autouse=True)
def _no_gateway_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings come from the test, never from the developer's shell."""

    import os

    for name in list(os.environ):
        if name.startswith("MCP_GATEWAY_"):
            monkeypatch.delenv(name)


@pytest.fixture(scope="session")
def _postgres() -> Iterator[tuple[PostgresServer, str]]:
    """The server, and a migrated database to copy for each test."""

    with postgres_server() as server:
        yield server, server.migrated_database()


@pytest.fixture(autouse=True)
def audit(_postgres: tuple[PostgresServer, str]) -> Iterator[AuditDatabase]:
    server, template = _postgres
    database = AuditDatabase(server=server, name=server.create_database(template=template))
    use_audit_database(database)
    yield database
    use_audit_database(None)


@pytest.fixture
async def gateway(tmp_path: Path) -> AsyncIterator[Gateway]:
    async with running_gateway(tmp_path) as running:
        yield running
