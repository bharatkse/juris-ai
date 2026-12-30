"""
E2E: nothing is sent, decided or resumed for a deleted conversation, against
the real database, also when the delete overlaps with the decision or the claim.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import text, update

from adapters.persistence.sqlalchemy.models.conversation import Conversation
from adapters.persistence.sqlalchemy.repositories.agent_action import AgentActionRepository
from adapters.persistence.sqlalchemy.repositories.approval import ApprovalRepository
from adapters.persistence.sqlalchemy.session import session_factory
from core.enums import AgentActionStatusEnum, ApprovalStatusEnum
from tests.e2e.hitl_helpers import (
    approve_then_final_script,
    legal_agent_may_send,
    scripted_boundaries,
    start_pending_send,
)
from tests.e2e.test_hitl_resume_concurrency import commit_decision_only, fetch_action

DELETED = "APPROVAL_CONVERSATION_DELETED"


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
    async with legal_agent_may_send():
        with scripted_boundaries(approve_then_final_script(), mcp_calls):
            approval = await start_pending_send(
                e2e_client, user=registered_user, conversation_id=conversation_id
            )
            yield approval["approval_id"]


async def _claim(approval_id: str) -> bool:
    action = await fetch_action(approval_id)
    async with session_factory() as session:
        claimed = await AgentActionRepository(session=session).claim_resume(
            action.id,
            approval_id=approval_id,
            decided_after=datetime.now(UTC) - timedelta(hours=24),
            stale_before=None,
        )
        await session.commit()
    return claimed


async def _delete(client: AsyncClient, conversation_id: str, user: dict) -> None:
    response = await client.delete(
        f"/api/v1/conversations/{conversation_id}", headers=user["headers"]
    )
    assert response.status_code in (200, 204), response.text


async def _someone_waits_for_a_lock() -> None:
    """Until another connection to this database waits for a lock."""

    async with asyncio.timeout(10), session_factory() as session:
        while True:
            waiting = await session.scalar(
                text(
                    "select count(*) from pg_stat_activity where wait_event_type = 'Lock' "
                    "and datname = current_database()"
                )
            )
            await session.rollback()
            if waiting:
                return
            await asyncio.sleep(0.05)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"decision": "approve"},
        {"decision": "reject"},
        {"decision": "edit", "edited_payload": {"subject": "Changed"}},
    ],
)
async def test_an_approval_in_a_deleted_conversation_cannot_be_decided(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    approval_id: str,
    mcp_calls: list,
    body: dict,
) -> None:
    await _delete(e2e_client, conversation_id, registered_user)

    response = await e2e_client.post(
        f"/api/v1/approvals/{approval_id}", json=body, headers=registered_user["headers"]
    )

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == DELETED
    assert mcp_calls == []


@pytest.mark.asyncio
async def test_an_approved_message_is_not_sent_once_its_conversation_is_deleted(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    approval_id: str,
    mcp_calls: list,
) -> None:
    await commit_decision_only(approval_id, registered_user["user_id"])
    await _delete(e2e_client, conversation_id, registered_user)

    response = await e2e_client.post(
        f"/api/v1/approvals/{approval_id}/resume", headers=registered_user["headers"]
    )

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == DELETED
    # And the claim itself, which is what allows a send.
    assert await _claim(approval_id) is False
    assert mcp_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("step", ["decision", "claim"])
async def test_a_delete_under_way_wins_over_the_decision_and_the_claim(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    approval_id: str,
    mcp_calls: list,
    step: str,
) -> None:
    if step == "claim":
        await commit_decision_only(approval_id, registered_user["user_id"])

    async with session_factory() as deleting:
        await deleting.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id)
            .values(deleted_at=datetime.now(UTC))
        )

        if step == "claim":
            waiting = asyncio.create_task(_claim(approval_id))
        else:
            waiting = asyncio.create_task(
                e2e_client.post(
                    f"/api/v1/approvals/{approval_id}",
                    json={"decision": "approve"},
                    headers=registered_user["headers"],
                )
            )
        await _someone_waits_for_a_lock()
        assert not waiting.done()
        await deleting.commit()

    outcome = await waiting

    if step == "claim":
        assert outcome is False
    else:
        assert (outcome.status_code, outcome.json()["error"]["code"]) == (409, DELETED)
    action = await fetch_action(approval_id)
    assert action.status is not AgentActionStatusEnum.EXECUTING
    assert mcp_calls == []


@pytest.mark.asyncio
async def test_a_delete_waits_for_a_claim_under_way(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    approval_id: str,
) -> None:
    await commit_decision_only(approval_id, registered_user["user_id"])
    action = await fetch_action(approval_id)

    async with session_factory() as claiming:
        assert await AgentActionRepository(session=claiming).claim_resume(
            action.id,
            approval_id=approval_id,
            decided_after=datetime.now(UTC) - timedelta(hours=24),
            stale_before=None,
        )
        deleting = asyncio.create_task(_delete(e2e_client, conversation_id, registered_user))
        await _someone_waits_for_a_lock()
        assert not deleting.done()
        await claiming.commit()

    await deleting
    # The send was started first, so the delete leaves it alone.
    assert (await fetch_action(approval_id)).status is AgentActionStatusEnum.EXECUTING


@pytest.mark.asyncio
async def test_the_conditional_updates_check_the_conversation_themselves(
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    approval_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With the lock taken away, the UPDATEs alone still refuse."""

    async def not_checked(self: Any, _id: str) -> bool:
        return True

    monkeypatch.setattr(AgentActionRepository, "lock_active_conversation", not_checked)
    monkeypatch.setattr(ApprovalRepository, "lock_active_conversation", not_checked)
    await _delete(e2e_client, conversation_id, registered_user)

    async with session_factory() as session:
        repository = ApprovalRepository(session=session)
        approval = await repository.get(approval_id)
        assert approval is not None
        approval.status = ApprovalStatusEnum.APPROVED
        assert await repository.save_decision(entity=approval) is False
        await session.rollback()

    await commit_decision_only(approval_id, registered_user["user_id"])
    assert await _claim(approval_id) is False
