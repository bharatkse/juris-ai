"""
The send switches without the API, run with the gateway's settings
(README.md, "Stopping sends"):

    python -m mcp_gateway.sends status
    python -m mcp_gateway.sends block --reason "..." [--server ... [--tool ...]]
    python -m mcp_gateway.sends allow --reason "..." [--server ... [--tool ...]]

A change is recorded in the audit like one made in the API, as "command:<who>".
Exit code 1 means that nothing was changed.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence

from juris_crypto import KeyConfigurationError

from mcp_gateway.audit.build import build_operator_engine
from mcp_gateway.audit.keys import AuditConfigurationError
from mcp_gateway.audit.recorder import Caller
from mcp_gateway.config import GatewaySettings
from mcp_gateway.registry.loader import load_registry
from mcp_gateway.sends.build import build_switches
from mcp_gateway.sends.switches import (
    SwitchesUnavailableError,
    SwitchState,
    UnknownScopeError,
)


def _reason(text: str) -> str:
    text = text.strip()
    if not 10 <= len(text) <= 500:
        raise argparse.ArgumentTypeError("say why, in 10 to 500 characters")
    return text


def _name(text: str) -> str:
    text = text.strip()
    if not text or len(text) > 200:
        raise argparse.ArgumentTypeError("a name of up to 200 characters")
    return text


async def _run(arguments: argparse.Namespace) -> None:
    settings = GatewaySettings()  # type: ignore[call-arg]
    engine = build_operator_engine(settings)
    try:
        switches = build_switches(
            settings, engine=engine, registry=load_registry(settings.REGISTRY_PATH)
        )
        if arguments.command == "status":
            state = await switches.state()
        else:
            state = await switches.change(
                server=arguments.server,
                tool=arguments.tool,
                blocked=arguments.command == "block",
                by=Caller(user_id=f"command:{arguments.by}"),
                reason=arguments.reason,
            )
    finally:
        await engine.dispose()
    print(_describe(state))


def _describe(state: SwitchState) -> str:
    lines = []
    if state.blocked_by_setting:
        lines.append("MCP_GATEWAY_BLOCK_WRITES is on: nothing is sent, whatever is below.")
    for switch in state.switches:
        name = " / ".join(part for part in (switch.server, switch.tool) if part) or "all sends"
        changed = (
            f"since {switch.changed_at:%Y-%m-%d %H:%M} UTC, by {switch.changed_by}"
            if switch.changed_at is not None
            else "never changed"
        )
        lines.append(f"{'BLOCKED' if switch.blocked else 'allowed'}  {name} ({changed})")
    lines.append(f"{state.running} send(s) still running; they are not stopped.")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mcp_gateway.sends")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="show the switches and the sends still running")
    for name, text in (("block", "stop sends"), ("allow", "let sends out again")):
        command = commands.add_parser(name, help=text)
        command.add_argument("--reason", type=_reason, required=True)
        command.add_argument("--by", type=_name, required=True, help="who changes it")
        command.add_argument("--server", type=_name, help="only this server's")
        command.add_argument("--tool", type=_name, help="only this tool of the server")
    arguments = parser.parse_args(argv)
    if getattr(arguments, "tool", None) and not arguments.server:
        parser.error("--tool needs --server")
    try:
        asyncio.run(_run(arguments))
        return 0
    except (AuditConfigurationError, KeyConfigurationError) as exc:
        print(f"error: {exc}", file=sys.stderr)
    except UnknownScopeError:
        print("error: no such server or tool that sends; nothing was changed", file=sys.stderr)
    except SwitchesUnavailableError:
        print("error: the gateway's database can't be used; nothing was changed", file=sys.stderr)
        print("To stop sends now, set MCP_GATEWAY_BLOCK_WRITES=true and restart", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
