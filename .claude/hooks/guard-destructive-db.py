#!/usr/bin/env python3
"""PreToolUse hook: keep destructive database commands away from the dev data.

On 2026-12-07 a test cleanup deleted the dev database's compliance_log
(docs/debug/2026-12-07-compliance-log-data-loss.md). This hook refuses Bash
commands that would destroy dev data, and explains why:

- deny: SQL that removes rows or schema (DELETE FROM, TRUNCATE, DROP
  TABLE/DATABASE/SCHEMA/..., ALTER TABLE ... DISABLE TRIGGER, dropdb) sent
  to Postgres (psql, `docker exec <postgres container>`, a Python/asyncpg
  one-liner), unless every database the command names ends in _test;
- deny: `docker volume rm` / `docker volume prune`, `docker system prune
  --volumes`, and `docker compose ... down -v/--volumes` (the dev data
  lives in volumes and bind mounts);
- ask: `./setup.sh --uninstall`/`--cleanup` and `make alembic-downgrade`.

Unlike guard-git-index.py, heredoc bodies are inspected, not stripped:
for `psql <<SQL` the body is exactly what runs. It reuses block-rm.py's
shell splitter only to find docker invocations; the SQL check reads the
whole command text. Independent of guard-git-index.py: each hook returns
its own decision and Claude Code applies the strictest.
"""

import importlib.util
import json
import os
import re
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "block_rm", Path(__file__).resolve().parent / "block-rm.py"
)
block_rm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(block_rm)

SEVERITY = {None: 0, "ask": 1, "deny": 2}

# Something in the command talks to Postgres.
POSTGRES_CLIENT = re.compile(
    r"\b(psql|pg_restore|dropdb|asyncpg|psycopg|sqlalchemy|juris_ai_postgres|db-query)\b"
)
DESTRUCTIVE_SQL = re.compile(
    r"\bDELETE\s+FROM\b|\bTRUNCATE\b|"
    r"\bDROP\s+(?:TABLE|DATABASE|SCHEMA|ROLE|USER|INDEX|VIEW|EXTENSION|TYPE|SEQUENCE|OWNED)\b|"
    r"\bALTER\s+TABLE\b[^;]*\bDISABLE\s+TRIGGER\b",
    re.IGNORECASE,
)
# Databases a command names: psql -d X / --dbname=X, DB_NAME=X, a URL path.
NAMED_DATABASE = re.compile(
    r"(?:-d\s+|--dbname[=\s]+|DB_NAME=|postgres(?:ql)?(?:\+\w+)?://[^/\s]+/)([A-Za-z0-9_]+)"
)


def worst(a, b):
    return a if SEVERITY[a[0]] >= SEVERITY[b[0]] else b


def only_test_databases(command):
    names = NAMED_DATABASE.findall(command)
    return bool(names) and all(name.endswith("_test") for name in names)


def classify_sql(command):
    match = DESTRUCTIVE_SQL.search(command)
    if POSTGRES_CLIENT.search(command) and match and not only_test_databases(command):
        return (
            "deny",
            f"destructive SQL ({match.group(0).split()[0].upper()} ...) against a database "
            "that isn't a *_test database; the dev data has no backup -- use the test "
            "database (make test-db) or ask the user to run it",
        )
    if re.search(r"(^|[\s;&|(])dropdb\b", command) and not only_test_databases(command):
        return "deny", "dropdb on a database that isn't a *_test database"
    return None, None


def classify_docker(args):
    if not args:
        return None, None
    if args[:2] in (["volume", "rm"], ["volume", "prune"]):
        return (
            "deny",
            f"docker volume {args[1]} removes persistent data (the dev database)",
        )
    if args[:2] == ["system", "prune"] and "--volumes" in args:
        return "deny", "docker system prune --volumes removes persistent data"
    if args[0] in ("compose", "docker-compose"):
        if "down" in args and ({"-v", "--volumes"} & set(args)):
            return "deny", "docker compose down -v removes the stack's volumes"
    return None, None


def classify_segment(words, depth):
    words = block_rm.strip_wrappers(words)
    if not words:
        return None, None
    name = os.path.basename(words[0])
    args = words[1:]
    if name == "docker":
        return classify_docker(args)
    if name == "docker-compose":
        return classify_docker(["compose", *args])
    if name == "setup.sh" and ({"--uninstall", "--cleanup"} & set(args)):
        return "ask", "setup.sh --uninstall/--cleanup can remove persistent data"
    if name == "make" and "alembic-downgrade" in args:
        return "ask", "alembic-downgrade drops schema objects in the dev database"
    if name in block_rm.SHELLS:
        for i, arg in enumerate(args):
            if arg.startswith("-") and not arg.startswith("--") and "c" in arg:
                if i + 1 < len(args):
                    return classify(args[i + 1], depth + 1)
    if name == "eval":
        return classify(" ".join(args), depth + 1)
    return None, None


def classify(command, depth=0):
    if depth > block_rm.MAX_DEPTH:
        return "ask", "command nesting too deep to inspect"
    result = classify_sql(command)
    for match in block_rm.SUBSTITUTION.finditer(command):
        result = worst(result, classify(match.group(1) or match.group(2), depth + 1))
    try:
        segments = list(block_rm.split_segments(command))
    except ValueError:
        if re.search(r"\bdocker\b.*\b(volume|down|prune)\b", command):
            return worst(
                result, ("ask", "unparsable command mentions a docker volume operation")
            )
        return result
    for seg in segments:
        result = worst(result, classify_segment(seg, depth))
    return result


def emit(decision, reason):
    json.dump(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": decision,
                "permissionDecisionReason": f"{reason} -- guard-destructive-db hook",
            }
        },
        sys.stdout,
    )


def main():
    try:
        command = json.load(sys.stdin).get("tool_input", {}).get("command", "")
        decision, reason = classify(command)
    except Exception as exc:
        # Fail towards a human: a parser bug must not let data loss through silently
        emit("ask", f"guard-destructive-db failed ({type(exc).__name__}: {exc})")
        return
    if decision:
        emit(decision, reason)


if __name__ == "__main__":
    main()
