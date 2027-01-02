"""
E2E: what a user may do follows users.role, read on every request, and the
operator commands that change it (wiring/cli/user_roles.py).

What each role may do is the access policy's (packages/authz) and tested there.
Here: the stored role is the one used, a change applies to the next request,
a change is recorded, and the last active admin can't be removed, even by two
changes at once.

RBAC is only the coarse gate: a member may ask for a send, but the send itself
still needs the user's approval (test_hitl_approval_flow.py).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select, update

import main
from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.models.user_role_change import UserRoleChange
from adapters.persistence.sqlalchemy.session import session_factory
from application.authorization.service import AuthorizationService
from core.enums import ActionTypeEnum
from core.exceptions.authorization import AuthorizationError
from wiring.cli import user_roles
from wiring.factories.authorization import create_authorization

# Classified SEND by the capability classifier -- an ordinary legal
# question the former "user-1" stub refused for every real user.
SEND_MESSAGE = "Is it legal to forward this email to the client?"
SETTINGS = "/api/v1/admin/settings"


@pytest_asyncio.fixture
async def authorization(e2e_client: AsyncClient) -> AuthorizationService:
    # e2e_client first: it resets the DB engine for this test's event loop.
    return create_authorization()


async def _set_role(user_id: str, role: str) -> None:
    async with session_factory() as session:
        await session.execute(update(User).where(User.id == user_id).values(role=role))
        await session.commit()


async def _role(user_id: str) -> str | None:
    async with session_factory() as session:
        return await session.scalar(select(User.role).where(User.id == user_id))


async def _changes(user_id: str) -> list[tuple[str, str, str, str]]:
    async with session_factory() as session:
        rows = await session.scalars(
            select(UserRoleChange)
            .where(UserRoleChange.user_id == user_id)
            .order_by(UserRoleChange.changed_at)
        )
        return [(row.old_role, row.new_role, row.changed_by, row.reason) for row in rows]


# --- The stored role ---------------------------------------------------------


async def test_a_new_user_is_a_member_who_may_ask_to_send(
    authorization: AuthorizationService, registered_user: dict
) -> None:
    user_id = registered_user["user_id"]
    assert await _role(user_id) == "member"

    analysis = await authorization.authorize_request(user_id=user_id, message=SEND_MESSAGE)
    assert ActionTypeEnum.SEND in analysis.action_types


async def test_a_reader_is_refused_a_send_request_over_http(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
) -> None:
    """
    Refused at request authorization, before planning, so no LLM call is
    made (the e2e hermetic_llm fixture would fail one).
    """

    await _set_role(registered_user["user_id"], "reader")

    response = await e2e_client.post(
        "/api/v1/chat",
        data={"conversation_id": conversation_id, "message": SEND_MESSAGE},
        headers=registered_user["headers"],
    )

    assert response.status_code == 400, response.text
    assert "not authorized" in response.json()["error"]["message"]


@pytest.mark.parametrize("role", ["reader", "no-such-role"])
async def test_a_role_change_applies_on_the_next_request(
    authorization: AuthorizationService, registered_user: dict, role: str
) -> None:
    user_id = registered_user["user_id"]
    await authorization.authorize_request(user_id=user_id, message=SEND_MESSAGE)

    await _set_role(user_id, role)
    with pytest.raises(AuthorizationError):
        await authorization.authorize_request(user_id=user_id, message=SEND_MESSAGE)

    await _set_role(user_id, "member")
    await authorization.authorize_request(user_id=user_id, message=SEND_MESSAGE)


@pytest.mark.parametrize("path", ["/api/v1/chat", "/api/v1/chat/stream"])
async def test_a_role_the_policy_does_not_know_cannot_chat(
    e2e_client: AsyncClient, registered_user: dict, conversation_id: str, path: str
) -> None:
    """A question that asks for no capability, so only the route's check stops it."""

    await _set_role(registered_user["user_id"], "no-such-role")

    response = await e2e_client.post(
        path,
        data={"conversation_id": conversation_id, "message": "What is Article 21?"},
        headers=registered_user["headers"],
    )
    stored = await e2e_client.get(
        f"/api/v1/conversations/{conversation_id}/messages", headers=registered_user["headers"]
    )

    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "CHAT_NOT_PERMITTED"
    # Their conversations stay readable; nothing was added.
    assert stored.status_code == 200
    assert stored.json()["data"]["items"] == []


# --- make admin-create-first / user-set-role ---------------------------------


@pytest_asyncio.fixture
async def no_admins(e2e_client: AsyncClient) -> AsyncIterator[None]:
    """Other tests leave admins behind: they are members during this test."""

    async with session_factory() as session:
        admins = list(await session.scalars(select(User.id).where(User.role == "admin")))
        await session.execute(update(User).where(User.id.in_(admins)).values(role="member"))
        await session.commit()
    yield
    async with session_factory() as session:
        await session.execute(update(User).where(User.id.in_(admins)).values(role="admin"))
        await session.commit()


async def _create_first(user: dict, *options: str, confirm: str | None = None) -> int:
    return await user_roles.run(
        ["create-first-admin", "--email", user["email"], "--by", "operator", *options],
        ask=lambda _: user["user_id"] if confirm is None else confirm,
    )


async def _set_role_by_command(user: dict, role: str) -> int:
    return await user_roles.run(
        ["set-role", "--email", user["email"], "--role", role]
        + ["--by", "operator", "--reason", "e2e"],
        ask=lambda _: user["user_id"],
    )


async def test_first_admin_is_confirmed_recorded_and_can_manage_settings(
    e2e_client: AsyncClient,
    registered_user: dict,
    second_registered_user: dict,
    no_admins: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    user_id, headers = registered_user["user_id"], registered_user["headers"]

    assert await _create_first(registered_user, confirm="yes") == 1
    assert await _role(user_id) == "member"
    assert (await e2e_client.get(SETTINGS, headers=headers)).status_code == 403

    assert await _create_first(registered_user) == 0
    shown = capsys.readouterr().out
    assert "NO TOKEN LIMITS" in shown
    assert user_id in shown
    assert await _role(user_id) == "admin"
    assert await _changes(user_id) == [("member", "admin", "operator", "first admin")]
    # The same login: no new token is needed.
    assert (await e2e_client.get(SETTINGS, headers=headers)).status_code == 200

    # A second one only when asked for.
    assert await _create_first(second_registered_user) == 1
    assert "already is an active admin" in capsys.readouterr().out
    assert await _create_first(second_registered_user, "--additional") == 0


async def test_the_last_active_admin_keeps_the_role(
    registered_user: dict,
    second_registered_user: dict,
    no_admins: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert await _create_first(registered_user) == 0
    # An admin who can't log in doesn't count.
    await _set_role(second_registered_user["user_id"], "admin")
    async with session_factory() as session:
        await session.execute(
            update(User).where(User.id == second_registered_user["user_id"]).values(is_active=False)
        )
        await session.commit()

    assert await _set_role_by_command(registered_user, "member") == 1

    assert "last active admin" in capsys.readouterr().out
    assert await _role(registered_user["user_id"]) == "admin"
    assert len(await _changes(registered_user["user_id"])) == 1


async def test_two_admins_removed_at_once_leave_one(
    register_user: Callable[[], Awaitable[dict]], no_admins: None
) -> None:
    for _ in range(5):
        first, second = await register_user(), await register_user()
        for user in (first, second):
            await _set_role(user["user_id"], "admin")

        results = await asyncio.gather(
            _set_role_by_command(first, "member"), _set_role_by_command(second, "member")
        )

        assert sorted(results) == [0, 1]
        roles = [await _role(user["user_id"]) for user in (first, second)]
        assert sorted(filter(None, roles)) == ["admin", "member"]
        for user in (first, second):
            await _set_role(user["user_id"], "member")


@pytest.mark.parametrize("role", ["member", "owner"])
async def test_no_change_and_an_unknown_role_are_refused(registered_user: dict, role: str) -> None:
    assert await _set_role_by_command(registered_user, role) == 1
    assert await _role(registered_user["user_id"]) == "member"
    assert await _changes(registered_user["user_id"]) == []


async def test_unknown_address_is_refused(e2e_client: AsyncClient) -> None:
    nobody = {"email": "nobody@example.invalid", "user_id": "x"}
    assert await _set_role_by_command(nobody, "admin") == 1


async def test_without_an_admin_the_api_starts_warns_and_keeps_settings_locked(
    e2e_client: AsyncClient,
    registered_user: dict,
    no_admins: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # e2e_client ran the whole startup; this is its check, now without admins.
    with caplog.at_level(logging.WARNING):
        await main.warn_without_active_admin()

    assert "There is no active admin" in caplog.text
    assert (await e2e_client.get("/api/v1/health")).status_code == 200
    settings = await e2e_client.get(SETTINGS, headers=registered_user["headers"])
    assert settings.status_code == 403
