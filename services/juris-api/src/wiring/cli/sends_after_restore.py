"""
After restoring a backup: cancel every approved message that the backup calls
not sent, because it may have been sent since (docs/runbooks/stop-sends.md).

    make sends-after-restore                                    # shows them, changes nothing
    make sends-after-restore-confirm REASON=... [BY=...] [WAITING=1]

WAITING=1 also closes the cards that still wait for a decision. Block sends in
the gateway before (MCP_GATEWAY_BLOCK_WRITES). No message text or recipient is
read or shown.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from collections.abc import Callable, Sequence

from adapters.persistence.sqlalchemy.session import engine, session_factory
from application.services.sends_after_restore import (
    CancelPlan,
    SendsAfterRestore,
    SendsChangedError,
    UnsentAction,
)


def _lines(items: Sequence[UnsentAction]) -> list[str]:
    return [
        f"    {item.approval_id}  {item.tool_name}"
        + (f", approved {item.decided_at:%Y-%m-%d %H:%M} UTC" if item.decided_at else "")
        for item in items
    ]


def describe(plan: CancelPlan, database: str) -> str:
    return "\n".join(
        [
            f"Database:                {database}",
            f"Approved, not sent:      {len(plan.approved)}",
            *_lines(plan.approved),
            f"Waiting for a decision:  {len(plan.waiting)} (only closed with WAITING=1)",
            *_lines(plan.waiting),
        ]
    )


async def run(
    argv: Sequence[str],
    *,
    sends: SendsAfterRestore,
    database: str,
    ask: Callable[[str], str] = input,
) -> int:
    parser = argparse.ArgumentParser(prog="sends_after_restore")
    parser.add_argument("--confirm", action="store_true", help="cancel them")
    parser.add_argument("--waiting", action="store_true", help="close waiting cards too")
    parser.add_argument("--reason", default="", help="why, 10 to 500 characters")
    parser.add_argument("--by", default="", help="who does it (default: your login name)")
    arguments = parser.parse_args(argv)
    reason = arguments.reason.strip()
    if arguments.confirm and not 10 <= len(reason) <= 500:
        print("Refused: say why (REASON=...), in 10 to 500 characters.")
        return 1

    plan = await sends.plan()
    print(describe(plan, database))
    if not arguments.confirm:
        print("\nNothing was changed.")
        return 0
    if not plan.approved and not (arguments.waiting and plan.waiting):
        print("\nNothing to cancel.")
        return 0

    print(
        "\nThis cancels them for good. Their users are told that the message may have been sent."
        + ("\nThe waiting cards expire." if arguments.waiting else "")
    )
    try:
        answer = ask("Type the database name to confirm: ")
    except EOFError:
        answer = ""
    if answer.strip() != database:
        print("Not confirmed. Nothing changed.")
        return 1

    try:
        done = await sends.cancel(
            shown=plan,
            with_waiting=arguments.waiting,
            by=arguments.by.strip() or getpass.getuser(),
            reason=reason,
        )
    except SendsChangedError:
        print("Refused: there is more to cancel now than shown above. Is the API still running?")
        return 1
    print(f"Done: {len(done.approved)} approved, {len(done.waiting)} waiting.")
    return 0


async def _main() -> int:
    try:
        return await run(
            sys.argv[1:],
            sends=SendsAfterRestore(session_factory=session_factory),
            database=engine.url.database or "",
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
