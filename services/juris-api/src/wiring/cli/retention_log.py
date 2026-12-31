"""
Check the chained record of purges and conversions (retention_records).
Read-only; exit code 1 if anything is wrong.

    make retention-verify [HEAD=<sequence>:<mac>]
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.session import engine, session_factory
from application.services.retention_log import RetentionLog
from wiring.factories.retention import create_retention_log


def _head(text: str) -> tuple[int, bytes]:
    sequence, _, mac = text.partition(":")
    try:
        head = int(sequence), bytes.fromhex(mac)
    except ValueError:
        raise argparse.ArgumentTypeError("expected <sequence>:<mac>") from None
    if len(head[1]) != 32:
        raise argparse.ArgumentTypeError("expected <sequence>:<mac>")
    return head


async def run(
    argv: Sequence[str],
    *,
    records: RetentionLog | None,
    sessions: Callable[[], AsyncSession] = session_factory,
) -> int:
    parser = argparse.ArgumentParser(prog="retention_log")
    parser.add_argument("--expect-head", type=_head, metavar="SEQUENCE:MAC")
    arguments = parser.parse_args(argv)
    if records is None:
        print("A retention key is missing (make retention-keys-setup; see the log above).")
        return 1

    async with sessions() as session:
        result = await records.verify(session, expected_head=arguments.expect_head)
    for problem in result.problems:
        print(f"PROBLEM  {problem}")
    print(f"{result.records} records, {len(result.problems)} problems.")
    if result.head is not None:
        print(f"Head: {result.head[0]}:{result.head[1].hex()}")
        print("Keep it apart from the database, for HEAD=.")
    return 1 if result.problems else 0


async def _main() -> int:
    try:
        return await run(sys.argv[1:], records=create_retention_log())
    finally:
        await engine.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
