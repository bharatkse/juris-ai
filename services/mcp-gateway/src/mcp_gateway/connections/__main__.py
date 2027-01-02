"""
The users' connections, run with the gateway's settings (README.md, "Integrations"):

    python -m mcp_gateway.connections forget-all             what would be deleted
    python -m mcp_gateway.connections forget-all --confirm   after a restore
    python -m mcp_gateway.connections rotate-keys            after a new connection key
    python -m mcp_gateway.connections check-keys             before relying on a key backup

Exit code 1: it failed, or something can't be opened with the loaded keys.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence

from juris_crypto import KeyConfigurationError

from mcp_gateway.audit.build import build_operator_engine
from mcp_gateway.audit.keys import AuditConfigurationError, load_audit_keys
from mcp_gateway.config import GatewaySettings
from mcp_gateway.connections.keys import load_connection_keys
from mcp_gateway.connections.store import DATABASE_ERRORS
from mcp_gateway.connections.upkeep import KeyReport, check_keys, forget_everything, rotate_keys


async def _run(arguments: argparse.Namespace) -> bool:
    settings = GatewaySettings()  # type: ignore[call-arg]
    engine = build_operator_engine(settings)
    try:
        if arguments.command == "forget-all":
            counts = await forget_everything(engine, dry_run=not arguments.confirm)
            print("Deleted:" if arguments.confirm else "Would delete (nothing was changed):")
            for name, count in counts.items():
                print(f"  {count}  {name}")
            if not arguments.confirm:
                print("Run it again with --confirm. Users then connect again.")
            return True
        keys = load_connection_keys(settings, load_audit_keys(settings))
        if arguments.command == "rotate-keys":
            report = await rotate_keys(engine, keys)
            print(f"{report.rewrapped} record(s) moved to key {keys.active_id}.")
        else:
            report = await check_keys(engine, keys)
            print(f"{sum(report.in_use.values())} record(s) checked.")
        return _report(report)
    finally:
        await engine.dispose()


def _report(report: KeyReport) -> bool:
    for key_id, count in sorted(report.in_use.items()):
        print(f"  key {key_id}: {count} record(s)")
    if report.failed:
        print(f"error: {len(report.failed)} record(s) can't be opened", file=sys.stderr)
    return not report.failed


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mcp_gateway.connections")
    commands = parser.add_subparsers(dest="command", required=True)
    forget = commands.add_parser("forget-all", help="delete every connection, after a restore")
    forget.add_argument("--confirm", action="store_true", help="really delete")
    commands.add_parser("rotate-keys", help="move everything to the active connection key")
    commands.add_parser("check-keys", help="check that the loaded keys open everything")
    try:
        return 0 if asyncio.run(_run(parser.parse_args(argv))) else 1
    except (AuditConfigurationError, KeyConfigurationError) as exc:
        print(f"error: {exc}", file=sys.stderr)
    except DATABASE_ERRORS as exc:
        print(f"error: the database can't be used ({type(exc).__name__})", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
