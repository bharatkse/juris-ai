"""
The audit's commands, run with the gateway's settings (README.md, "Audit"):

    python -m mcp_gateway.audit verify [--expect-head <sequence>:<mac>]
    python -m mcp_gateway.audit check-keys
    python -m mcp_gateway.audit rotate

Exit code 1 means a problem was found. They print IDs and counts, never
content.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from asyncpg import PostgresError  # type: ignore[import-untyped]
from juris_crypto import KeyConfigurationError
from sqlalchemy.exc import SQLAlchemyError

from mcp_gateway.audit.build import build_operator_engine, build_outbox
from mcp_gateway.audit.keys import AuditConfigurationError, load_audit_keys
from mcp_gateway.audit.rotate import RotationReport, rotate
from mcp_gateway.audit.store import Head
from mcp_gateway.audit.verify import Verification, check_keys, verify
from mcp_gateway.config import GatewaySettings

# A call may still be running until then.
_UNFINISHED_AFTER = timedelta(minutes=5)


def _head(text: str) -> Head:
    sequence, _, mac = text.partition(":")
    try:
        head = Head(int(sequence), bytes.fromhex(mac))
    except ValueError:
        head = None
    if head is None or len(head.mac) != 32:
        raise argparse.ArgumentTypeError("expected <sequence>:<mac>, as verify prints it")
    return head


async def _run(arguments: argparse.Namespace) -> bool:
    settings = GatewaySettings()  # type: ignore[call-arg]
    keys = load_audit_keys(settings)
    outbox = build_outbox(settings, keys)
    engine = build_operator_engine(settings)
    try:
        if arguments.command == "verify":
            return _print_verification(
                await verify(
                    engine,
                    keys.chain,
                    outbox,
                    now=datetime.now(UTC),
                    unfinished_after=_UNFINISHED_AFTER,
                    expected_head=arguments.expect_head,
                )
            )
        if arguments.command == "check-keys":
            problems = await check_keys(engine, keys, outbox)
            print("\n".join(problems) or "The loaded keys open every record.")
            return not problems
        return _print_rotation(await rotate(engine, keys, outbox))
    finally:
        await engine.dispose()


def _print_verification(result: Verification) -> bool:
    for problem in result.problems:
        print(f"PROBLEM  {problem}")
    for call_id in result.unfinished:
        print(f"UNFINISHED  call {call_id}: no outcome was recorded; it may have been made")
    if result.waiting_in_outbox:
        print(f"{result.waiting_in_outbox} records wait in the outbox.")
    print(
        f"{result.records} records, {len(result.problems)} problems,"
        f" {len(result.unfinished)} unfinished calls."
    )
    if result.head is not None:
        print(f"Head: {result.head.sequence}:{result.head.mac.hex()}")
        print("Keep it apart from the database, for --expect-head.")
    return not result.problems


def _print_rotation(report: RotationReport) -> bool:
    print(f"{report.rewrapped} data keys rewrapped, {report.reindexed} records indexed again.")
    for record_id in report.failed:
        print(f"PROBLEM  record {record_id}: the loaded keys don't open it")
    if report.outbox_unreadable:
        print(f"PROBLEM  outbox: {report.outbox_unreadable} entries don't open")
    for purpose, used in (("content", report.content_in_use), ("index", report.index_in_use)):
        for key_id, count in used.items():
            print(
                f"The old {purpose} key {key_id!r} is still needed by {count} records. Run again."
            )
        if not used:
            print(f"No old {purpose} key is needed any more.")
    for key_id, count in report.chain_in_use.items():
        print(f"Keep the old chain key {key_id!r}: {count} records are verified with it.")
    return not (report.failed or report.outbox_unreadable)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mcp_gateway.audit")
    commands = parser.add_subparsers(dest="command", required=True)
    verifying = commands.add_parser("verify", help="check the chain and find unfinished calls")
    verifying.add_argument(
        "--expect-head", type=_head, metavar="SEQUENCE:MAC", help="a head kept from an earlier run"
    )
    commands.add_parser("check-keys", help="check that the loaded keys open what is stored")
    commands.add_parser("rotate", help="move stored records to the active keys")
    arguments = parser.parse_args(argv)
    try:
        return 0 if asyncio.run(_run(arguments)) else 1
    except (AuditConfigurationError, KeyConfigurationError) as exc:
        print(f"error: {exc}", file=sys.stderr)
    except (SQLAlchemyError, PostgresError, OSError) as exc:
        # The text could name the database's address or a value.
        print(f"error: the audit database can't be read ({type(exc).__name__})", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
