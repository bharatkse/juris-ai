"""
Conversations deleted CONVERSATION_PURGE_DAYS ago or more: what would be deleted
for good, and the confirmation that turns that on.

    make conversation-purge                     # shows counts, changes nothing
    make conversation-purge-confirm [BY=...]    # once per database, and again for
                                                # a shorter period

No title or message text is read or shown.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from collections.abc import Callable, Sequence

from adapters.persistence.sqlalchemy.session import engine
from application.services.agent_state_cleanup import CleanupRefusedError
from application.services.conversation_purge import (
    OVERDUE_DAYS,
    PURGE_LIMIT,
    ConversationPurge,
    PurgePlan,
)
from core.enums import PurgeBlockerEnum
from wiring.factories.agent_state import create_conversation_purge

_REASONS = {
    PurgeBlockerEnum.AGENT_STATE: "agent state",
    PurgeBlockerEnum.RUN_RECORD: "run record",
    PurgeBlockerEnum.SENDING: "send in progress",
    PurgeBlockerEnum.STORED_FILES: "stored files",
}


def _purging(plan: PurgePlan) -> str:
    if plan.days is None:
        return "OFF (CONVERSATION_PURGE_DAYS is empty)"
    if not plan.has_keys:
        return "STOPPED: a retention key is missing (make retention-keys-setup)"
    if plan.confirmed_days is None:
        return "OFF until it is confirmed"
    if not plan.on:
        return f"STOPPED: the period is shorter than the {plan.confirmed_days} days that were confirmed"
    return "on"


def describe(plan: PurgePlan, database: str) -> str:
    lines = [
        f"Database:             {database}",
        f"Period:               {'none' if plan.days is None else f'{plan.days} days'}",
        f"Purging:              {_purging(plan)}",
        f"Agent state cleanup:  {'on' if plan.state_cleanup_on else 'OFF until its first run is confirmed'}",
    ]
    if plan.days is None:
        return "\n".join(lines)

    ready, waiting, later, overdue = plan.ready, plan.waiting, plan.later, plan.overdue
    lines += [
        "",
        f"Would be purged now:  {len(ready)} conversations"
        f" ({sum(found.messages for found in ready)} messages)",
        *(
            f"    {found.id}  deleted {found.deleted_at:%Y-%m-%d}: {found.messages} messages"
            for found in ready
        ),
        f"Due, but waiting:     {len(waiting)} conversations",
        *(
            f"    {found.id}  deleted {found.deleted_at:%Y-%m-%d}: waits for "
            + ", ".join(_REASONS[blocker] for blocker in found.blockers)
            for found in waiting
        ),
        f"Not due yet:          {len(later)} conversations"
        f" ({sum(found.messages for found in later)} messages)"
        + (f", the next on {later[0].due_at:%Y-%m-%d}" if later else ""),
        (
            f"Over {OVERDUE_DAYS} days overdue:  {len(overdue)} conversations"
            if plan.has_keys
            else f"Overdue, no key:      {len(overdue)} conversations"
        ),
        *(
            f"    {found.id}  due {found.due_at:%Y-%m-%d}: "
            + (
                ", ".join(_REASONS[blocker] for blocker in found.blockers)
                or "nothing blocks it (see Purging above, or the API's log for a failure)"
            )
            for found in overdue
        ),
    ]
    return "\n".join(lines)


async def run(
    argv: Sequence[str],
    *,
    purge: ConversationPurge,
    database: str,
    ask: Callable[[str], str] = input,
) -> int:
    parser = argparse.ArgumentParser(prog="conversation_purge")
    parser.add_argument("--confirm", action="store_true", help="confirm the period and purge")
    parser.add_argument("--by", default="", help="who confirms it (default: your login name)")
    arguments = parser.parse_args(argv)

    plan = await purge.plan()
    print(describe(plan, database))
    if not arguments.confirm:
        print("\nNothing was changed.")
        return 0
    if plan.days is None:
        print("\nPurging is off, so there is nothing to confirm.")
        return 1
    if not plan.has_keys:
        print("\nRefused: a retention key is missing, so nothing would be purged.")
        return 1
    if plan.confirmed:
        print("\nAlready confirmed on this database. Nothing to do.")
        return 0

    print(
        "\nThis deletes the conversations listed first FOR GOOD"
        + (
            f" (the first {PURGE_LIMIT} now, the API does the rest)"
            if len(plan.ready) > PURGE_LIMIT
            else ""
        )
        + ", and from then on the API does the same\n"
        f"for every conversation {plan.days} days after it was deleted."
    )
    try:
        answer = ask("Type the database name to confirm: ")
    except EOFError:
        answer = ""
    if answer.strip() != database:
        print("Not confirmed. Nothing changed.")
        return 1

    try:
        done = await purge.confirm(
            shown=plan, confirmed_by=arguments.by.strip() or getpass.getuser()
        )
    except CleanupRefusedError as exc:
        print(f"Refused: {exc}")
        return 1
    print(f"Done: {done['purged']} conversations were deleted for good. Purging is on.")
    if done["failed"]:
        print(f"{done['failed']} failed; the API tries them again. See the log above.")
    return 0


async def _main() -> int:
    try:
        return await run(
            sys.argv[1:],
            purge=create_conversation_purge(),
            database=engine.url.database or "",
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
