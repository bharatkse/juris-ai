"""
E2E: what a user may do follows users.role, read on every request.

What each role may do is the access policy's (packages/authz) and tested there.
Here: the stored role is the one used, and a change applies to the next request.

RBAC is only the coarse gate: a member may ask for a send, but the send itself
still needs the user's approval (test_hitl_approval_flow.py).
"""

from __future__ import annotations

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select, update

from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.session import session_factory
from application.authorization.service import AuthorizationService
from core.enums import ActionTypeEnum
from core.exceptions.authorization import AuthorizationError
from wiring.factories.authorization import create_authorization

# Classified SEND by the capability classifier -- an ordinary legal
# question the former "user-1" stub refused for every real user.
SEND_MESSAGE = "Is it legal to forward this email to the client?"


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
