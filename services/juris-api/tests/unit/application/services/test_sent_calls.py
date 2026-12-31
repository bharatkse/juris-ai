"""SentCallsReader: which of a turn's stored actions were sent, or may have been."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from application.services.sent_calls import AgentActionRepository, SentCallsReader
from core.constants import SEND_OUTCOME_KEY, TOOL_RESULT_KEY
from core.dto.agent_action import SentCallDTO
from core.enums import AgentActionStatusEnum

DRAFT = {"to": "a@example.com", "subject": "S", "body": "B"}
SENT = {TOOL_RESULT_KEY: {"content": "Message sent.", "success": True}}


async def _read(
    result: dict[str, Any] | None,
    *,
    edited_payload: dict[str, Any] | None = None,
    status: AgentActionStatusEnum = AgentActionStatusEnum.COMPLETED,
) -> list[SentCallDTO]:
    now = datetime.now(UTC)
    action = SimpleNamespace(
        tool_name="email_send", parameters=DRAFT, result=result, status=status, updated_at=now
    )
    approval = SimpleNamespace(edited_payload=edited_payload, decided_at=now)
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    lookup = AsyncMock(return_value=[(action, approval)])
    with patch.object(AgentActionRepository, "list_decided_sends", lookup):
        calls = await SentCallsReader(session_factory=lambda: session)(thread_id="t", user_id="u")
    lookup.assert_awaited_once_with(thread_id="t", user_id="u")
    session.__aexit__.assert_awaited_once()
    return calls


async def test_a_sent_call_is_given_as_proposed_and_as_edited() -> None:
    (call,) = await _read(SENT, edited_payload={"body": "Edited"})

    assert call == SentCallDTO(
        tool_name="email_send", proposed=DRAFT, sent={**DRAFT, "body": "Edited"}, confirmed=True
    )


@pytest.mark.parametrize(
    ("result", "status"),
    [
        ({**SENT, SEND_OUTCOME_KEY: "unknown"}, AgentActionStatusEnum.COMPLETED),
        (None, AgentActionStatusEnum.EXECUTING),
        ({}, AgentActionStatusEnum.FAILED),
    ],
    ids=["unknown", "still-sending", "no-proof"],
)
async def test_a_call_that_may_have_gone_out_is_not_confirmed(
    result: dict[str, Any] | None, status: AgentActionStatusEnum
) -> None:
    (call,) = await _read(result, status=status)

    assert not call.confirmed


@pytest.mark.parametrize(
    ("result", "status"),
    [
        (None, AgentActionStatusEnum.PENDING_APPROVAL),
        ({SEND_OUTCOME_KEY: "not_sent"}, AgentActionStatusEnum.FAILED),
        ({**SENT, SEND_OUTCOME_KEY: "refused"}, AgentActionStatusEnum.COMPLETED),
    ],
    ids=["never-ran", "not-sent", "refused"],
)
async def test_a_call_that_did_not_go_out_is_left_out(
    result: dict[str, Any] | None, status: AgentActionStatusEnum
) -> None:
    assert await _read(result, status=status) == []
