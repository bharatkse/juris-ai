"""
Saved agent state of deleted conversations: what would be deleted, and the
confirmation that turns the automatic cleanup on.

    make agent-state-cleanup                     # shows counts, changes nothing
    make agent-state-cleanup-confirm [BY=...]    # the first run, once per database

Until the first run is confirmed, the API deletes nothing on this database. No
message text is read or shown.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from collections import Counter
from collections.abc import Callable, Sequence

from adapters.persistence.sqlalchemy.repositories.agent_run import SavedRun
from adapters.persistence.sqlalchemy.session import engine
from application.services.agent_state_cleanup import (
    AgentStateCleanup,
    CleanupPlan,
    CleanupRefusedError,
)
from wiring.factories.agent_state import create_agent_state_cleanup


def _by_conversation(runs: Sequence[SavedRun]) -> list[str]:
    counts = Counter((run.conversation_id, run.conversation, run.recorded) for run in runs)
    return [
        f"    {conversation_id}  {state}: {count} runs, by {'run record' if recorded else 'match'}"
        for (conversation_id, state, recorded), count in sorted(counts.items(), key=str)
    ]


def describe(plan: CleanupPlan, database: str) -> str:
    total = ", ".join(f"{count} {table}" for table, count in plan.rows.items())
    lines = [
        f"Database:               {database}",
        f"Automatic cleanup:      {'on' if plan.confirmed else 'OFF until the first run is confirmed'}",
        "",
        f"Would be deleted now:   {len(plan.delete)} runs ({total})",
        *_by_conversation(plan.delete),
        f"Deleted chat, waiting:  {len(plan.wait)} runs still running or sending",
        f"Second check pending:   {len(plan.recheck)} runs",
        f"Kept, chat still there: {len(plan.keep)} runs",
        *_by_conversation(plan.keep),
        f"Unclear, left alone:    {len(plan.unclear)} runs with no proven conversation",
    ]
    return "\n".join(lines)


async def run(
    argv: Sequence[str],
    *,
    cleanup: AgentStateCleanup,
    database: str,
    ask: Callable[[str], str] = input,
) -> int:
    parser = argparse.ArgumentParser(prog="agent_state_cleanup")
    parser.add_argument("--confirm", action="store_true", help="make the first run")
    parser.add_argument("--by", default="", help="who confirms it (default: your login name)")
    arguments = parser.parse_args(argv)

    plan = await cleanup.plan()
    print(describe(plan, database))
    if not arguments.confirm:
        print("\nNothing was changed.")
        return 0
    if plan.confirmed:
        print("\nAlready confirmed on this database. Nothing to do.")
        return 0

    print(
        "\nThis deletes the saved state listed above FOR GOOD, and from then on the API does "
        "the same\nfor every conversation that is deleted. Messages are not touched."
    )
    try:
        answer = ask("Type the database name to confirm: ")
    except EOFError:
        answer = ""
    if answer.strip() != database:
        print("Not confirmed. Nothing changed.")
        return 1

    try:
        done = await cleanup.confirm(
            shown=plan, confirmed_by=arguments.by.strip() or getpass.getuser()
        )
    except CleanupRefusedError as exc:
        print(f"Refused: {exc}")
        return 1
    print(f"Done: the state of {done['deleted']} runs was deleted. Automatic cleanup is on.")
    return 0


async def _main() -> int:
    try:
        return await run(
            sys.argv[1:],
            cleanup=create_agent_state_cleanup(),
            database=engine.url.database or "",
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
