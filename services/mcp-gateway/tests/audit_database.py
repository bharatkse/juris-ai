"""
A Postgres server of the tests' own, in a container that keeps nothing: the
audit's roles belong to a whole server, and tests stop it and tamper with it.

Standard library only: juris-api's e2e tests load this file too.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

GATEWAY = Path(__file__).resolve().parents[1]
IMAGE = os.environ.get("GATEWAY_TEST_POSTGRES_IMAGE", "pgvector/pgvector:pg16")
PASSWORD = "only-for-these-tests"


def _docker(*arguments: str, check: bool = True) -> str:
    result = subprocess.run(["docker", *arguments], capture_output=True, text=True)
    if check and result.returncode:
        raise RuntimeError(f"docker {arguments[0]} failed: {result.stderr.strip()}")
    return result.stdout.strip()


@dataclass(frozen=True)
class PostgresServer:
    container: str
    port: int

    def url(self, database: str, role: str = "postgres") -> str:
        return f"postgresql+asyncpg://{role}:{PASSWORD}@127.0.0.1:{self.port}/{database}"

    def sql(self, statement: str, *, database: str = "postgres") -> str:
        return _docker(
            "exec", self.container, "psql", "-qAt", "-v", "ON_ERROR_STOP=1",
            "-U", "postgres", "-d", database, "-c", statement,
        )  # fmt: skip

    def create_database(self, *, template: str = "template1") -> str:
        name = f"audit_{uuid.uuid4().hex[:12]}_test"
        self.sql(f'CREATE DATABASE "{name}" TEMPLATE "{template}"')
        return name

    def migrated_database(self, *, sends_allowed: bool = True) -> str:
        """A database with the gateway's roles and tables, and sends switched on."""

        name = self.create_database()
        subprocess.run(
            [GATEWAY / "scripts" / "setup_audit_roles.sh"],
            env={
                "PATH": os.environ["PATH"],
                "HOME": os.environ.get("HOME", "/"),
                "POSTGRES_CONTAINER": self.container,
                "DB_USER": "postgres",
                "DB_NAME": name,
                "WRITER_PASSWORD": PASSWORD,
                "OPERATOR_PASSWORD": PASSWORD,
            },
            check=True,
            capture_output=True,
        )
        self.alembic(name, "upgrade", "head")
        if sends_allowed:
            self.sql(
                "INSERT INTO mcp_gateway.send_switches VALUES ('', '', false, now(), 'test')",
                database=name,
            )
        return name

    def alembic(self, database: str, *arguments: str) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *arguments],
            cwd=GATEWAY,
            env={
                "PATH": os.environ["PATH"],
                "PYTHONPATH": "src",
                "MCP_GATEWAY_AUDIT_ADMIN_DATABASE_URL": self.url(database),
            },
            capture_output=True,
            text=True,
        )
        if result.returncode:
            raise RuntimeError(result.stderr[-2000:])
        return result

    def pause(self) -> None:
        """Nothing answers, as when a machine is gone."""

        _docker("pause", self.container)

    def resume(self) -> None:
        _docker("unpause", self.container)


@contextmanager
def postgres_server() -> Iterator[PostgresServer]:
    container = f"mcp-gateway-test-{uuid.uuid4().hex[:12]}"
    _docker(
        "run", "--detach", "--rm", "--name", container,
        "--env", f"POSTGRES_PASSWORD={PASSWORD}",
        "--publish", "127.0.0.1::5432",
        "--tmpfs", "/var/lib/postgresql/data",
        IMAGE, "-c", "fsync=off", "-c", "max_connections=200",
    )  # fmt: skip
    try:
        port = int(_docker("port", container, "5432").splitlines()[0].rsplit(":", 1)[1])
        server = PostgresServer(container=container, port=port)
        deadline = time.monotonic() + 60
        # Over TCP: while it initialises, the server listens on its socket only.
        ready = ("exec", container, "pg_isready", "-h", "127.0.0.1", "-U", "postgres")
        while "accepting" not in _docker(*ready, check=False):
            if time.monotonic() > deadline:
                raise RuntimeError("Postgres did not start.")
            time.sleep(0.1)
        yield server
    finally:
        _docker("rm", "--force", container, check=False)


if __name__ == "__main__":
    # `make gateway-alembic-revision`: a new revision from tables.py.
    if len(sys.argv) != 3 or sys.argv[1] != "revision" or not sys.argv[2]:
        raise SystemExit("Usage: audit_database.py revision <message>")
    with postgres_server() as running:
        database = running.migrated_database(sends_allowed=False)
        print(running.alembic(database, "revision", "--autogenerate", "-m", sys.argv[2]).stdout)
