"""
Change a user's role from the command line. Nobody can do it through the API.

    make admin-create-first EMAIL=... [REASON=...] [ADDITIONAL=1]
    make user-set-role EMAIL=... ROLE=... REASON=...

The user registers first, like anyone else. The command shows the account and
what the change means, asks for confirmation, and records the change in
user_role_changes. Exits 1 if refused or not confirmed; then nothing changed.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from collections.abc import Callable, Sequence

from adapters.persistence.sqlalchemy.session import engine, session_factory
from application.services.user_roles import Account, UserRoleService
from core.constants import ADMIN_USER_ROLE
from core.exceptions.authorization import RoleChangeRefusedError
from wiring.factories.access_policy import get_policy_engine

_BECOMES_ADMIN = (
    "As admin, this account:\n"
    "  - has NO TOKEN LIMITS: the daily and weekly limits no longer apply to it\n"
    "  - can change the global settings, provider keys and everyone's quotas"
)
_STOPS_BEING_ADMIN = (
    "This account can no longer change global settings, and gets the token limits of its new role."
)


def _arguments(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="user_roles", description="Change a user's role.")
    commands = parser.add_subparsers(dest="command", required=True)

    first = commands.add_parser("create-first-admin", help="make a registered user admin")
    first.add_argument("--additional", action="store_true", help="although there is an admin")
    first.add_argument("--reason", default="")
    first.set_defaults(role=ADMIN_USER_ROLE)

    change = commands.add_parser("set-role", help="give a user another role")
    change.add_argument("--role", required=True)
    change.add_argument("--reason", required=True)
    change.set_defaults(additional=True)

    for command in (first, change):
        command.add_argument("--email", required=True)
        command.add_argument(
            "--by", default="", help="who makes the change (default: your login name)"
        )

    arguments = parser.parse_args(argv)
    if arguments.command == "create-first-admin" and not arguments.reason.strip():
        arguments.reason = "additional admin" if arguments.additional else "first admin"
    return arguments


def _describe(account: Account, new_role: str) -> str:
    lines = [
        f"Account:     {account.email}",
        f"User ID:     {account.user_id}",
        f"Registered:  {account.registered_at:%Y-%m-%d %H:%M %Z}",
        f"Active:      {'yes' if account.is_active else 'NO'}",
        f"Role:        {account.role} -> {new_role}",
    ]
    if new_role == ADMIN_USER_ROLE:
        lines += ["", _BECOMES_ADMIN]
    elif account.role == ADMIN_USER_ROLE:
        lines += ["", _STOPS_BEING_ADMIN]
    return "\n".join(lines)


async def run(argv: Sequence[str], *, ask: Callable[[str], str] = input) -> int:
    arguments = _arguments(argv)
    changed_by = arguments.by.strip() or getpass.getuser()

    async with session_factory() as session:
        service = UserRoleService(session=session, roles=get_policy_engine().policy.roles)
        try:
            account = await service.find(email=arguments.email)
            # No transaction stays open while someone reads the screen.
            await session.rollback()

            print(_describe(account, arguments.role))
            print(f"\nRecorded as made by '{changed_by}', reason: {arguments.reason.strip()}")
            try:
                answer = ask("Type the user ID to confirm: ")
            except EOFError:
                answer = ""
            if answer.strip() != account.user_id:
                print("Not confirmed. Nothing changed.")
                return 1

            await service.change(
                account=account,
                new_role=arguments.role,
                changed_by=changed_by,
                reason=arguments.reason,
                only_first_admin=not arguments.additional,
            )
        except RoleChangeRefusedError as exc:
            print(f"Refused: {exc} Nothing changed.")
            return 1

    print(f"Done: the role is now '{arguments.role}'. It applies from the next request.")
    return 0


async def _main() -> int:
    try:
        return await run(sys.argv[1:])
    finally:
        await engine.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
