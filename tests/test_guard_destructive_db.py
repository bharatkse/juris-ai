"""Tests for the .claude/hooks/guard-destructive-db.py PreToolUse hook.

Run with: make test-root TARGET=tests/test_guard_destructive_db.py
"""

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

HOOK_PATH = (
    Path(__file__).resolve().parent.parent
    / ".claude"
    / "hooks"
    / "guard-destructive-db.py"
)

_spec = importlib.util.spec_from_file_location("guard_destructive_db", HOOK_PATH)
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)

PG = 'docker exec juris_ai_postgres sh -c \'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'


@pytest.mark.parametrize(
    "command",
    [
        f'{PG} -c \\"DELETE FROM compliance_log\\"\'',
        'psql -d juris_ai_db -c "TRUNCATE conversation_events"',
        'psql -d juris_ai_db -c "drop table roles"',
        "docker exec -i juris_ai_postgres psql -U u -d juris_ai_db <<'SQL'\nDELETE FROM users;\nSQL",
        'psql -c "ALTER TABLE compliance_log DISABLE TRIGGER compliance_log_immutable_guard_trigger"',
        "dropdb -U u juris_ai_db",
        "docker volume rm juris-ai-server_model_cache",
        "docker volume prune -f",
        "docker system prune -a --volumes",
        "docker compose -f docker/server/docker-compose.yml down -v",
        "docker-compose down --volumes",
        "cd x && bash -c 'docker volume rm data'",
        "python -c \"import asyncpg; ... await c.execute('DELETE FROM users')\"",
    ],
)
def test_destructive_commands_are_denied(command):
    decision, reason = guard.classify(command)
    assert decision == "deny", command
    assert reason


@pytest.mark.parametrize(
    "command",
    [
        'make db-query SQL="select count(*) from compliance_log"',
        f'{PG} -c \\"select * from pg_stat_activity\\"\'',
        'psql -d juris_ai_db_test -c "DELETE FROM compliance_log WHERE id = 1"',
        "DB_NAME=juris_ai_db_test poetry run pytest tests/e2e  # sqlalchemy DELETE inside",
        "make test-e2e TARGET=test_compliance_log_immutability.py",
        "docker compose -f docker/server/docker-compose.yml up -d --force-recreate api",
        "docker volume ls",
        "grep -rn 'DELETE FROM' services/backend/tests",
        "git add -A",  # guard-git-index's job, not this hook's
    ],
)
def test_other_commands_pass(command):
    assert guard.classify(command) == (None, None), command


@pytest.mark.parametrize(
    "command", ["./setup.sh --uninstall --bundle server", "make alembic-downgrade"]
)
def test_data_removing_lifecycle_commands_ask(command):
    assert guard.classify(command)[0] == "ask"


def _run(command):
    stdin = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    return subprocess.run(
        [str(HOOK_PATH)], input=stdin, capture_output=True, text=True, check=True
    ).stdout


def test_the_hook_emits_a_deny_with_its_reason():
    decision = json.loads(_run("docker volume rm pgdata"))["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    assert "guard-destructive-db" in decision["permissionDecisionReason"]


def test_a_harmless_command_produces_no_output():
    assert _run("ls -la") == ""
