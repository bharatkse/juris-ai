"""
E2E: what a user sees about an approved send, and what a retry may do, against
the real database: the claim's SQL, a failure at every step after the send,
a cut connection, late results, and the state a reloaded conversation shows.

The states themselves, row by row: tests/unit/application/services/
test_approval_state.py.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
import pytest_asyncio
from httpx import AsyncClient, Response
from sqlalchemy import event, text, update

from adapters.clients.mcp.registry import MCPServerRegistry
from adapters.persistence.sqlalchemy.models.approval import Approval
from adapters.persistence.sqlalchemy.repositories.agent_action import AgentActionRepository
from adapters.persistence.sqlalchemy.repositories.approval import ApprovalRepository
from adapters.persistence.sqlalchemy.session import engine, session_factory
from agentic.orchestration.orchestrator import AIOrchestrator
from application.services.approval_state import ApprovalTimeLimits
from application.services.hitl_resume import HitlResumeService
from application.services.message import MessageService
from application.services.token_quota import TokenQuotaService
from config.settings import get_settings
from core.enums import AgentActionStatusEnum, ApprovalDecisionEnum, ApprovalStatusEnum
from core.exceptions.mcp import MCPToolCallError
from tests.e2e.hitl_helpers import (
    SENT_TEXT,
    final_decision,
    legal_agent_may_send,
    scripted_boundaries,
    send_decision,
    start_pending_send,
)
from tests.e2e.test_hitl_resume_concurrency import (
    commit_decision_only,
    fetch_action,
    set_action,
)

SENT_RESULT = {
    "tool_name": "email_send",
    "success": True,
    "content": SENT_TEXT,
    "evidence": [],
    "execution_metadata": {},
    "error": None,
}


@pytest.fixture
def mcp_calls() -> list[dict[str, Any]]:
    return []


@pytest_asyncio.fixture
async def approval_id(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    mcp_calls: list[dict[str, Any]],
) -> AsyncIterator[str]:
    # Enough decisions for the pause, and two resumes of it.
    script = [send_decision(), send_decision(), final_decision(), send_decision(), final_decision()]
    async with legal_agent_may_send():
        with scripted_boundaries(script, mcp_calls):
            approval = await start_pending_send(
                e2e_client, user=registered_user, conversation_id=conversation_id
            )
            yield approval["approval_id"]


class Api:
    """The three requests a card is made of."""

    def __init__(self, client: AsyncClient, user: dict, conversation_id: str, approval_id: str):
        self._client = client
        self._headers = user["headers"]
        self._conversation_id = conversation_id
        self._approval_id = approval_id

    async def approve(self) -> dict[str, Any]:
        response = await self._client.post(
            f"/api/v1/approvals/{self._approval_id}",
            json={"decision": "approve"},
            headers=self._headers,
        )
        assert response.status_code == 200, response.text
        return dict(response.json()["data"])

    async def resume(self, **request: Any) -> Response:
        return await self._client.post(
            f"/api/v1/approvals/{self._approval_id}/resume", headers=self._headers, **request
        )

    async def force_is_refused(self) -> None:
        for request in (
            {"params": {"force": "true"}},
            {"params": {"force": "false"}},
            {"json": {"force": True}},
        ):
            response = await self.resume(**request)
            assert response.status_code == 422, response.text
            assert response.json()["error"]["code"] == "VALIDATION_ERROR"

    async def refused(self) -> str:
        """The error code of a retry; with `force` it isn't even looked at."""

        response = await self.resume()
        assert response.status_code == 409, response.text
        await self.force_is_refused()
        return str(response.json()["error"]["code"])

    async def card(self) -> tuple[str | None, str | None, bool]:
        """What a reloaded conversation shows."""

        response = await self._client.get(
            f"/api/v1/conversations/{self._conversation_id}/messages", headers=self._headers
        )
        assert response.status_code == 200, response.text
        (approval,) = (
            message["metadata"]["approval"]
            for message in response.json()["data"]["items"]
            if message["metadata"].get("approval")
        )
        assert approval["approval_id"] == self._approval_id
        return approval["resume_status"], approval["send_outcome"], approval["can_retry"]


@pytest.fixture
def api(
    e2e_client: AsyncClient, registered_user: dict, conversation_id: str, approval_id: str
) -> Api:
    return Api(e2e_client, registered_user, conversation_id, approval_id)


# ---------------------------------------------------------------------------
# The claim
# ---------------------------------------------------------------------------

DAY = timedelta(hours=24)
MOMENT = timedelta(seconds=20)
HOUR = timedelta(hours=1)
Action = AgentActionStatusEnum
DECIDED = {
    "approve": ApprovalStatusEnum.APPROVED,
    "edit": ApprovalStatusEnum.EDITED,
    "reject": ApprovalStatusEnum.REJECTED,
    None: ApprovalStatusEnum.WAITING,
}


CLAIMS: list[tuple[str | None, Action, dict[str, Any] | None, timedelta, timedelta, bool]] = [
    # Never sent, on both sides of the 24 hours.
    ("approve", Action.PENDING_APPROVAL, None, DAY - MOMENT, HOUR, True),
    ("approve", Action.PENDING_APPROVAL, None, DAY + MOMENT, HOUR, False),
    ("approve", Action.FAILED, {"send_outcome": "not_sent"}, DAY - MOMENT, HOUR, True),
    ("approve", Action.FAILED, {"send_outcome": "not_sent"}, DAY + MOMENT, HOUR, False),
    ("edit", Action.FAILED, {"send_outcome": "not_sent"}, DAY - MOMENT, HOUR, True),
    ("edit", Action.FAILED, {"send_outcome": "not_sent"}, DAY + MOMENT, HOUR, False),
    # Sent already: finishing sends nothing, so it has no limit.
    ("approve", Action.FAILED, {"tool_result": SENT_RESULT}, 30 * DAY, HOUR, True),
    ("approve", Action.EXECUTING, {"tool_result": SENT_RESULT}, 30 * DAY, HOUR, True),
    ("approve", Action.EXECUTING, {"tool_result": SENT_RESULT}, HOUR, MOMENT, False),
    ("reject", Action.PENDING_APPROVAL, None, 30 * DAY, HOUR, True),
    ("reject", Action.EXECUTING, None, 30 * DAY, HOUR, True),
    # Nobody knows whether it was sent: never, however old.
    ("approve", Action.FAILED, {"error": "OperationalError"}, HOUR, HOUR, False),
    ("approve", Action.FAILED, None, HOUR, HOUR, False),
    ("approve", Action.EXECUTING, None, HOUR, HOUR, False),
    ("approve", Action.EXECUTING, {"send_outcome": "not_sent"}, HOUR, HOUR, False),
    # Finished.
    ("approve", Action.COMPLETED, {"tool_result": SENT_RESULT}, HOUR, HOUR, False),
    ("reject", Action.REJECTED, None, HOUR, HOUR, False),
    # Undecided.
    (None, Action.PENDING_APPROVAL, None, HOUR, HOUR, False),
]


async def _set_rows(
    approval_id: str,
    *,
    decision: str | None,
    decided_ago: timedelta,
    status: AgentActionStatusEnum,
    result: dict[str, Any] | None,
    updated_ago: timedelta,
) -> None:
    """Put this test's own approval and its action into a given state."""

    now = datetime.now(UTC)
    async with session_factory() as session:
        await session.execute(
            update(Approval)
            .where(Approval.id == approval_id)
            .values(
                status=DECIDED[decision],
                decision_type=decision and ApprovalDecisionEnum(decision),
                decided_at=decision and now - decided_ago,
            )
        )
        await session.commit()
    await set_action(approval_id, status=status, result=result, updated_at=now - updated_ago)


@pytest.mark.asyncio
async def test_what_the_claim_accepts(approval_id: str) -> None:
    action_id = (await fetch_action(approval_id)).id

    async def claim() -> bool:
        limits = ApprovalTimeLimits.at(datetime.now(UTC))
        async with session_factory() as session:
            won = await AgentActionRepository(session=session).claim_resume(
                action_id,
                approval_id=approval_id,
                decided_after=limits.send_decided_after,
                stale_before=limits.stale_before,
            )
            await session.commit()
        return won

    for case in CLAIMS:
        decision, status, result, decided_ago, updated_ago, claimed = case
        await _set_rows(
            approval_id,
            decision=decision,
            decided_ago=decided_ago,
            status=status,
            result=result,
            updated_ago=updated_ago,
        )
        # Several at once: at most one may send.
        won = await asyncio.gather(*(claim() for _ in range(4)))
        assert sum(won) == claimed, case


@pytest.mark.asyncio
async def test_an_approval_does_not_claim_another_one_s_action(
    registered_user: dict, approval_id: str
) -> None:
    await commit_decision_only(approval_id, registered_user["user_id"])
    limits = ApprovalTimeLimits.at(datetime.now(UTC))

    async with session_factory() as session:
        assert not await AgentActionRepository(session=session).claim_resume(
            (await fetch_action(approval_id)).id,
            approval_id="appr_" + "0" * 32,
            decided_after=limits.send_decided_after,
            stale_before=limits.stale_before,
        )


@pytest.mark.parametrize(("decided_ago", "sends"), [(DAY - MOMENT, True), (DAY + MOMENT, False)])
@pytest.mark.asyncio
async def test_an_unsent_message_can_be_retried_for_24_hours(
    api: Api,
    registered_user: dict,
    approval_id: str,
    mcp_calls: list[dict[str, Any]],
    decided_ago: timedelta,
    sends: bool,
) -> None:
    await commit_decision_only(approval_id, registered_user["user_id"], decided_ago=decided_ago)
    assert await api.card() == ("failed", "not_sent", sends)

    if sends:
        # The one state in which a retry does send: `force` sends nothing.
        await api.force_is_refused()
        assert mcp_calls == []
        assert await api.card() == ("failed", "not_sent", True)

        response = await api.resume()
        assert response.status_code == 200, response.text
        assert response.json()["data"]["send_outcome"] == "sent"
        assert await api.card() == ("completed", "sent", False)
    else:
        assert await api.refused() == "APPROVAL_SEND_EXPIRED"
        assert await api.card() == ("failed", "not_sent", False)
    assert len(mcp_calls) == sends


# ---------------------------------------------------------------------------
# After the send
# ---------------------------------------------------------------------------


def _failing(owner: type, method: str, *, calls: Callable[[int], bool] = lambda n: n == 1) -> Any:
    """Make chosen calls of a method fail (counted from 1)."""

    original = getattr(owner, method)
    count = 0

    async def fake(self: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal count
        count += 1
        if calls(count):
            raise RuntimeError(f"{method} failed")
        return await original(self, *args, **kwargs)

    return patch.object(owner, method, fake)


# HitlResumeService.commit: 1 the claim, 2 the send's result, then either its
# second try (3) or the finished turn (3), or the failure record.
@pytest.mark.parametrize(
    ("broken", "first", "retry"),
    [
        (lambda: _failing(HitlResumeService, "commit", calls=lambda n: n == 2), "completed", None),
        (lambda: _failing(TokenQuotaService, "read"), "failed", 200),
        (lambda: _failing(AIOrchestrator, "resume"), "failed", 200),
        (lambda: _failing(MessageService, "create"), "failed", 200),
        (lambda: _failing(HitlResumeService, "commit", calls=lambda n: n == 3), "failed", 200),
    ],
    ids=["storing_the_result", "reading_the_quota", "the_graph", "the_answer", "the_last_commit"],
)
@pytest.mark.asyncio
async def test_a_failure_after_the_send_never_sends_again(
    api: Api,
    mcp_calls: list[dict[str, Any]],
    broken: Callable[[], Any],
    first: str,
    retry: int | None,
) -> None:
    with broken():
        approved = await api.approve()

    assert (approved["resume_status"], approved["send_outcome"]) == (first, "sent")
    assert await api.card() == (first, "sent", retry is not None)

    if retry is None:
        assert await api.refused() == "APPROVAL_RESUME_NOT_ALLOWED"
    else:
        response = await api.resume()
        assert response.status_code == retry, response.text
        assert await api.card() == ("completed", "sent", False)
    assert len(mcp_calls) == 1


@pytest.mark.asyncio
async def test_when_the_failure_cannot_be_recorded_either_nothing_is_sent_again(
    api: Api, approval_id: str, mcp_calls: list[dict[str, Any]]
) -> None:
    """The graph breaks, then the database does: the row still says who sent."""

    with (
        _failing(AIOrchestrator, "resume"),
        _failing(HitlResumeService, "commit", calls=lambda n: n >= 3),
    ):
        approved = await api.approve()

    assert approved["send_outcome"] == "sent"
    assert await api.card() == ("in_progress", "sent", False)
    assert await api.refused() == "APPROVAL_RESUME_IN_PROGRESS"

    await set_action(approval_id, updated_at=datetime.now(UTC) - HOUR)
    assert await api.card() == ("failed", "sent", True)
    assert (await api.resume()).status_code == 200
    assert len(mcp_calls) == 1


@pytest.mark.asyncio
async def test_a_send_that_could_not_be_recorded_is_unknown_for_good(
    api: Api, approval_id: str, mcp_calls: list[dict[str, Any]]
) -> None:
    with _failing(HitlResumeService, "commit", calls=lambda n: n >= 2):
        approved = await api.approve()
    assert approved["send_outcome"] == "unknown"
    assert approved["can_retry"] is False

    # Until the limit another process could still be sending, for all we know.
    limit = get_settings().mcp_gateway.sending_shown_s
    await set_action(approval_id, updated_at=datetime.now(UTC) - timedelta(seconds=limit - 20))
    assert await api.card() == ("in_progress", "sending", False)
    assert await api.refused() == "APPROVAL_RESUME_IN_PROGRESS"

    await set_action(approval_id, updated_at=datetime.now(UTC) - timedelta(seconds=limit + 1))
    assert await api.card() == ("failed", "unknown", False)
    assert await api.refused() == "APPROVAL_OUTCOME_UNKNOWN"
    assert len(mcp_calls) == 1


def _during_the_send(action: Callable[[], Any]) -> Any:
    """Run something once the message is out, before its answer is back."""

    scripted_call_tool = MCPServerRegistry.call_tool

    async def call_tool(self: MCPServerRegistry, **kwargs: Any) -> Any:
        result = await scripted_call_tool(self, **kwargs)
        await action()
        return result

    return patch.object(MCPServerRegistry, "call_tool", call_tool)


@pytest.mark.asyncio
async def test_a_database_connection_cut_right_after_the_send(
    api: Api, mcp_calls: list[dict[str, Any]]
) -> None:
    cut: list[int] = []

    async def cut_connections() -> None:
        # The application's role only; this test database is ours alone.
        async with session_factory() as session:
            rows = await session.execute(
                text(
                    "SELECT pid, pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE usename = current_user AND datname = current_database() "
                    "AND pid <> pg_backend_pid()"
                )
            )
            cut.extend(row[0] for row in rows)

    with _during_the_send(cut_connections):
        approved = await api.approve()

    assert cut, "no connection was cut"
    assert (approved["resume_status"], approved["send_outcome"]) == ("completed", "sent")
    assert await api.card() == ("completed", "sent", False)
    assert await api.refused() == "APPROVAL_RESUME_NOT_ALLOWED"
    assert len(mcp_calls) == 1


@pytest.mark.asyncio
async def test_a_result_that_comes_late_is_saved_and_shown(
    api: Api, approval_id: str, mcp_calls: list[dict[str, Any]]
) -> None:
    """The send takes longer than it is shown as sending."""

    async def look_meanwhile() -> None:
        await set_action(approval_id, updated_at=datetime.now(UTC) - HOUR)
        assert await api.card() == ("failed", "unknown", False)
        assert await api.refused() == "APPROVAL_OUTCOME_UNKNOWN"

    with _during_the_send(look_meanwhile):
        approved = await api.approve()

    assert (approved["resume_status"], approved["send_outcome"]) == ("completed", "sent")
    assert await api.card() == ("completed", "sent", False)
    assert await api.refused() == "APPROVAL_RESUME_NOT_ALLOWED"
    assert len(mcp_calls) == 1


@pytest.mark.asyncio
async def test_a_new_request_after_unknown_is_a_new_approval_and_one_new_send(
    api: Api,
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    approval_id: str,
    mcp_calls: list[dict[str, Any]],
) -> None:
    """The same message to the same person, in the same conversation."""

    async def lost_connection() -> None:
        raise MCPToolCallError("connection lost")

    with _during_the_send(lost_connection):
        assert (await api.approve())["send_outcome"] == "unknown"
    assert await api.refused() == "APPROVAL_OUTCOME_UNKNOWN"
    assert len(mcp_calls) == 1

    script = [send_decision(), send_decision(), final_decision()]
    with scripted_boundaries(script, again := []):
        second = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )
        assert second["approval_id"] != approval_id
        response = await e2e_client.post(
            f"/api/v1/approvals/{second['approval_id']}",
            json={"decision": "approve"},
            headers=registered_user["headers"],
        )
    assert response.json()["data"]["send_outcome"] == "sent", response.text

    first, new = await fetch_action(approval_id), await fetch_action(second["approval_id"])
    assert first.id != new.id
    assert first.parameters == new.parameters
    assert len(again) == 1
    assert again[0]["arguments"] == mcp_calls[0]["arguments"]


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


OLD_ROWS: list[
    tuple[str | None, Action, dict[str, Any] | None, timedelta, tuple[str | None, str | None]]
] = [
    # Rows as the previous version left them, months ago.
    ("approve", Action.COMPLETED, {"tool_result": SENT_RESULT}, DAY, ("completed", "sent")),
    ("approve", Action.FAILED, {"tool_result": SENT_RESULT}, DAY, ("failed", "sent")),
    (
        "approve",
        Action.COMPLETED,
        {"tool_result": {**SENT_RESULT, "content": "Email send failed."}},
        DAY,
        ("completed", "unknown"),
    ),
    (
        "approve",
        Action.COMPLETED,
        {
            "tool_result": {
                **SENT_RESULT,
                "success": False,
                "execution_metadata": {"error_type": "PermissionDenied"},
            }
        },
        DAY,
        ("completed", "refused"),
    ),
    ("approve", Action.EXECUTING, None, DAY, ("failed", "unknown")),
    ("approve", Action.FAILED, {"error": "RuntimeError"}, DAY, ("failed", "unknown")),
    ("reject", Action.REJECTED, {"content": "Not sent."}, DAY, ("completed", None)),
    (None, Action.PENDING_APPROVAL, None, DAY, (None, None)),
]


@pytest.mark.asyncio
async def test_a_reloaded_conversation_shows_old_rows_as_they_are(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    approval_id: str,
) -> None:
    for case in OLD_ROWS:
        decision, status, result, age, card = case
        await _set_rows(
            approval_id,
            decision=decision,
            decided_ago=age,
            status=status,
            result=result,
            updated_ago=age,
        )

        response = await e2e_client.get(
            f"/api/v1/conversations/{conversation_id}/messages", headers=registered_user["headers"]
        )
        approval = response.json()["data"]["items"][1]["metadata"]["approval"]

        assert (approval.get("resume_status"), approval.get("send_outcome")) == card, case
        assert approval["status"] == DECIDED[decision].value, case


@pytest.mark.asyncio
async def test_a_page_reads_its_approvals_in_one_query_and_only_the_users_own(
    e2e_client: AsyncClient,
    registered_user: dict,
    second_registered_user: dict,
    conversation_id: str,
    approval_id: str,
) -> None:
    ids = [approval_id]
    for _ in range(2):
        with scripted_boundaries([send_decision()], []):
            approval = await start_pending_send(
                e2e_client, user=registered_user, conversation_id=conversation_id
            )
        ids.append(approval["approval_id"])

    statements: list[str] = []

    def record(_connection: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        response = await e2e_client.get(
            f"/api/v1/conversations/{conversation_id}/messages", headers=registered_user["headers"]
        )
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)

    shown = [
        message["metadata"]["approval"]
        for message in response.json()["data"]["items"]
        if message["metadata"].get("approval")
    ]
    assert [approval["approval_id"] for approval in shown] == ids
    assert all(approval["can_retry"] is False for approval in shown)
    assert len([sql for sql in statements if "approvals" in sql or "agent_actions" in sql]) == 1

    async with session_factory() as session:
        repository = ApprovalRepository(session=session)
        own = await repository.list_with_actions(
            approval_ids=ids, requested_by=registered_user["user_id"]
        )
        others = await repository.list_with_actions(
            approval_ids=ids, requested_by=second_registered_user["user_id"]
        )
    assert {approval.id for approval, _ in own} == set(ids)
    assert others == []
