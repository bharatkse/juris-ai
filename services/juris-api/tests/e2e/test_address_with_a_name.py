"""
E2E: the agent drafts an email to "Name <address>". The user sees one card, for
the plain address, and nothing about the refused version; or, if the agent never
gets it right, what to do about it.
"""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient

from tests.e2e.hitl_helpers import CHAT_MESSAGE, DRAFT, FINAL_ANSWER, send_decision, sent_arguments
from tests.e2e.test_resume_answers import Turn, turn  # noqa: F401  a fixture

NAMED, PLAIN = "Bharat <a@x.com>", "a@x.com"

pytestmark = pytest.mark.asyncio


async def _messages(client: AsyncClient, conversation_id: str, user: dict) -> list[dict[str, Any]]:
    response = await client.get(
        f"/api/v1/conversations/{conversation_id}/messages", headers=user["headers"]
    )
    return list(response.json()["data"]["items"])


@pytest.mark.parametrize(
    ("wrong", "right"),
    [
        ({"to": NAMED}, {"to": PLAIN}),
        ({"cc": [NAMED]}, {"cc": [PLAIN]}),
        ({"bcc": [NAMED]}, {"bcc": [PLAIN]}),
        (
            {"cc": ["b@x.com", NAMED], "bcc": ["c@x.com"]},
            {"cc": ["b@x.com", PLAIN], "bcc": ["c@x.com"]},
        ),
    ],
    ids=["to", "cc", "bcc", "one of several"],
)
async def test_one_card_for_the_plain_address_and_one_email(
    turn: Turn,  # noqa: F811
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    wrong: dict[str, Any],
    right: dict[str, Any],
) -> None:
    turn.will_decide({**DRAFT, **wrong}, {**DRAFT, **right})
    card = await turn.ask()

    asked, answer = await _messages(e2e_client, conversation_id, registered_user)
    assert asked["content"] == CHAT_MESSAGE
    assert answer["metadata"]["approval"]["approval_id"] == card
    for text in ("went wrong", "wasn't valid", "invalid", "Bharat"):
        assert text not in str(answer)

    draft = await e2e_client.get(
        f"/api/v1/approvals/{card}/draft", headers=registered_user["headers"]
    )
    assert draft.json()["data"]["fields"] == {**DRAFT, **right}

    turn.will_decide(None)
    done = await turn.approve(card)
    assert done["send_outcome"] == "sent"
    assert turn.sent == [sent_arguments({**DRAFT, **right})]
    assert (await turn.last())["content"] == FINAL_ANSWER


async def test_a_name_every_time_ends_with_what_to_do(
    turn: Turn,  # noqa: F811
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
) -> None:
    turn.decisions[:] = [send_decision({**DRAFT, "to": NAMED}) for _ in range(8)]
    response = await e2e_client.post(
        "/api/v1/chat",
        data={"conversation_id": conversation_id, "message": CHAT_MESSAGE},
        headers=registered_user["headers"],
    )
    turn.decisions.clear()

    assert response.status_code == 200, response.text
    answer = await turn.last()
    assert "approval" not in answer["metadata"]
    assert (
        "I couldn't prepare the email because an address wasn't valid. Nothing was sent. "
        "Please give me just the address, without a name."
    ) in answer["content"]
    assert "Bharat" not in answer["content"]
    assert turn.sent == []
