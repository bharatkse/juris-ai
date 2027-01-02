"""scripts/setup_audit.sh: what `make gateway-audit-setup` runs."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from audit_database import GATEWAY, PASSWORD
from harness import AuditDatabase
from juris_crypto import parse_keyring


def _setup(audit: AuditDatabase, database: str, secrets: Path) -> str:
    result = subprocess.run(
        [GATEWAY / "scripts" / "setup_audit.sh"],
        env={
            "PATH": os.environ["PATH"],
            "HOME": os.environ.get("HOME", "/"),
            "PYTHON": sys.executable,
            "SECRETS_DIR": str(secrets),
            "POSTGRES_CONTAINER": audit.server.container,
            "DB_USER": "postgres",
            "DB_PASSWORD": PASSWORD,
            "DB_NAME": database,
            "DB_PORT": str(audit.server.port),
        },
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout + result.stderr


def test_setup_creates_what_is_missing_and_replaces_nothing(
    audit: AuditDatabase, tmp_path: Path
) -> None:
    database, secrets = audit.server.create_database(), tmp_path / "secrets"

    try:
        output = _setup(audit, database, secrets)
        files = {path.name: path.read_text() for path in secrets.iterdir()}
        again = _setup(audit, database, secrets)
    finally:
        # The roles are the whole server's: the other tests know this password.
        for role in ("mcp_gateway_writer", "mcp_gateway_operator"):
            audit.server.sql(f"ALTER ROLE {role} PASSWORD '{PASSWORD}'")

    assert files.keys() == {
        "audit_content_keys",
        "audit_index_keys",
        "audit_chain_keys",
        "connection_keys",
        "audit_database_url",
        "audit_operator_database_url",
    }
    assert {path.name: path.read_text() for path in secrets.iterdir()} == files
    assert all(path.stat().st_mode & 0o077 == 0 for path in (secrets, *secrets.iterdir()))
    keys = {
        parse_keyring(files[name], purpose=name).active for name in files if name.endswith("_keys")
    }
    assert len(keys) == 4
    assert files["audit_database_url"].startswith("postgresql+asyncpg://mcp_gateway_writer:")
    assert "kept" in again
    assert "created" not in again
    count = audit.server.sql("SELECT count(*) FROM mcp_gateway.audit_records", database=database)
    assert count == "0"
    # Nothing secret on the screen.
    for name, text in files.items():
        secret = text.split()[1] if name.endswith("keys") else text.split(":")[2].split("@")[0]
        assert secret not in output + again
