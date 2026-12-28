"""SentCallsReader: which of a turn's stored actions count as sent."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from application.services.sent_calls import AgentActionRepository, SentCallsReader
from core.constants import TOOL_RESULT_KEY
from core.utils.canonical_json import canonical_json

DRAFT = {"to": "a@example.com", "subject": "S", "body": "B"}
SENT = {TOOL_RESULT_KEY: {"content": "Message sent.", "success": True}}


async def _read(*rows: tuple[Any, ...]) -> list[list[str]]:
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    lookup = AsyncMock(return_value=list(rows))
    with patch.object(AgentActionRepository, "list_decided_sends", lookup):
        calls = await SentCallsReader(session_factory=lambda: session)(thread_id="t", user_id="u")
    lookup.assert_awaited_once_with(thread_id="t", user_id="u")
    session.__aexit__.assert_awaited_once()
    return calls


async def test_a_sent_call_counts_as_proposed_and_as_edited() -> None:
    calls = await _read(("email_send", DRAFT, {"body": "Edited"}, SENT))

    assert calls == [
        ["email_send", canonical_json(DRAFT)],
        ["email_send", canonical_json({**DRAFT, "body": "Edited"})],
    ]


@pytest.mark.parametrize(
    "result",
    [
        None,
        {},
        {TOOL_RESULT_KEY: {"content": "", "success": False, "error_message": "refused"}},
    ],
    ids=["never-ran", "no-result", "refused"],
)
async def test_a_call_that_did_not_go_out_does_not_count(result: dict | None) -> None:
    assert await _read(("email_send", DRAFT, None, result)) == []
