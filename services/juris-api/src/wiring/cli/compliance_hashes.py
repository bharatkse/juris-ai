"""
Plain hashes that older versions wrote to the compliance log: how many there
are, and their conversion to keyed ones.

    make compliance-hashes                                # counts, changes nothing
    make compliance-hashes-convert BACKUP=<file> [BY=...] # asks first

Needs a backup of this database made with pg_dump --format=custom in the last
24 hours that holds every row to be changed. It keeps the plain hashes: delete
it once you no longer need it.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import re
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from adapters.persistence.sqlalchemy.session import admin_engine, admin_session_factory
from application.services.compliance_hash_conversion import (
    ComplianceHashConversion,
    ConversionPlan,
    ConversionRefusedError,
)
from wiring.factories.retention import create_compliance_hasher, create_retention_log

_MAX_AGE_S = 24 * 3600
_PG_RESTORE = ("docker", "exec", "-i", "juris_ai_postgres", "pg_restore")


def read_backup(
    path: Path, *, database: str, pg_restore: Sequence[str] = _PG_RESTORE
) -> dict[str, str]:
    """
    The compliance log's rows in a backup, as text by row ID.
    ConversionRefusedError if it isn't a recent backup of this database.
    """

    if not path.is_file():
        raise ConversionRefusedError(f"There is no backup file {path}.")
    if time.time() - path.stat().st_mtime > _MAX_AGE_S:
        raise ConversionRefusedError("The backup is older than 24 hours.")

    contents = _run([*pg_restore, "--list"], path)
    name = re.search(r"^;\s+dbname: (.+)$", contents, re.MULTILINE)
    if name is None or name.group(1).strip() != database:
        raise ConversionRefusedError(f"The backup is not one of {database}.")

    table = _run([*pg_restore, "--data-only", "--table=compliance_log", "--file=-"], path)
    header = re.search(r"^COPY \S*compliance_log \((.+)\) FROM stdin;$", table, re.MULTILINE)
    if header is None:
        raise ConversionRefusedError("The backup has no compliance log.")
    column = [name.strip(' "') for name in header.group(1).split(",")].index("id")
    rows = {}
    for line in table[header.end() + 1 :].split("\n"):
        if line == "\\.":
            break
        rows[line.split("\t")[column]] = line
    return rows


def _run(command: Sequence[str], backup: Path) -> str:
    with backup.open("rb") as file:
        done = subprocess.run(command, stdin=file, capture_output=True)
    if done.returncode:
        raise ConversionRefusedError(
            "pg_restore can't read the backup (is it pg_dump --format=custom?)."
        )
    return done.stdout.decode()


def describe(plan: ConversionPlan, database: str) -> str:
    return "\n".join(
        [
            f"Database:      {database}",
            f"Plain hashes:  {len(plan.rows)} rows",
            *(f"    {event_type}: {count}" for event_type, count in sorted(plan.counts.items())),
        ]
    )


async def run(
    argv: Sequence[str],
    *,
    conversion: ComplianceHashConversion | None,
    database: str,
    ask: Callable[[str], str] = input,
    backup_rows: Callable[..., Mapping[str, str]] = read_backup,
) -> int:
    """``conversion``: None when a key is missing."""

    parser = argparse.ArgumentParser(prog="compliance_hashes")
    parser.add_argument("--convert", action="store_true")
    parser.add_argument("--backup", default="", help="a pg_dump --format=custom file")
    parser.add_argument("--by", default="", help="who converts (default: your login name)")
    arguments = parser.parse_args(argv)
    if conversion is None:
        print("Refused: a retention key is missing (make retention-keys-setup; see the log above).")
        return 1

    plan = await conversion.plan()
    print(describe(plan, database))
    if not arguments.convert:
        print("\nNothing was changed.")
        return 0
    if not plan.rows:
        print("\nThere is nothing to convert.")
        return 0

    try:
        if not arguments.backup:
            raise ConversionRefusedError("Name a backup file (BACKUP=<file>).")
        backup = backup_rows(Path(arguments.backup), database=database)
        if missing := plan.missing_from(backup):
            raise ConversionRefusedError(f"The backup lacks {len(missing)} of these rows.")
        print(f"\nThe backup holds all {len(plan.rows)} rows as they are now.")
        print("They get keyed hashes. The plain ones are then only in the backup.")
        try:
            answer = ask("Type the database name to convert: ")
        except EOFError:
            answer = ""
        if answer.strip() != database:
            print("Not confirmed. Nothing changed.")
            return 1
        done = await conversion.convert(
            shown=plan, backup=backup, actor=arguments.by.strip() or getpass.getuser()
        )
    except ConversionRefusedError as exc:
        print(f"Refused: {exc} Nothing was changed.")
        return 1
    print(f"Done: {done.total()} rows converted, and recorded in retention_records.")
    return 0


async def _main() -> int:
    records = create_retention_log()
    try:
        return await run(
            sys.argv[1:],
            conversion=(
                ComplianceHashConversion(
                    admin_session_factory=admin_session_factory,
                    hasher=create_compliance_hasher(),
                    records=records,
                )
                if records is not None
                else None
            ),
            database=admin_engine.url.database or "",
        )
    finally:
        await admin_engine.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
