"""
E2E: the send limits, counted in the real database. Which sends take a slot,
which get it back, two sends racing for the last one, and what the user sees.

The windows and counts run in a transaction that is rolled back; the global
limit is set relative to what other tests left in the shared table.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic.migration import MigrationContext
from alembic.operations import Operations
from httpx import AsyncClient
from sqlalchemy import Connection, delete, func, inspect, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.clients.mcp.registry import MCPServerRegistry
from adapters.persistence.sqlalchemy.models.send_slot import SendSlot
from adapters.persistence.sqlalchemy.repositories import send_slot
from adapters.persistence.sqlalchemy.repositories.send_slot import (
    DAY,
    HOUR,
    KEPT_FOR,
    LimitReached,
    SendLimits,
    SendSlotRepository,
)
from adapters.persistence.sqlalchemy.session import (
    admin_engine,
    dispose_engine,
    session_factory,
)
from agentic.orchestration.orchestrator import AIOrchestrator
from config.settings import get_settings
from core.dto.clients.mcp import MCPCallOutcome
from core.enums import NotSentReasonEnum
from core.exceptions.mcp import MCPOutcomeUnknownError, MCPToolCallError
from tests.e2e.hitl_helpers import (
    DRAFT,
    final_decision,
    legal_agent_may_send,
    scripted_boundaries,
    send_decision,
    start_pending_send,
)
from tests.e2e.test_hitl_resume_concurrency import fetch_action

pytestmark = pytest.mark.asyncio

REVISION = "adapters.persistence.sqlalchemy.migrations.versions.27abae7044d2_add_send_slots"
MINUTE = timedelta(minutes=1)
NO_LIMIT = 1_000_000
Reason = NotSentReasonEnum


def limits(
    *, per_hour: int = NO_LIMIT, per_day: int = NO_LIMIT, everyone: int = NO_LIMIT
) -> SendLimits:
    return SendLimits(user_per_hour=per_hour, user_per_day=per_day, global_per_day=everyone)


# ---------------------------------------------------------------------------
# Counting
# ---------------------------------------------------------------------------


class Slots:
    """Slots in one transaction, which is rolled back."""

    def __init__(self, session: AsyncSession, now: datetime) -> None:
        self.session = session
        self.now = now
        self.user = f"limits-{uuid4().hex}"

    async def used(self, count: int, *, ago: timedelta, user: str | None = None) -> None:
        self.session.add_all(
            SendSlot(
                agent_action_id=f"limits-{uuid4().hex}",
                user_id=user or self.user,
                taken_at=self.now - ago,
            )
            for _ in range(count)
        )
        await self.session.flush()

    async def take(self, allowed: SendLimits, action: str | None = None) -> LimitReached | None:
        return await SendSlotRepository(session=self.session).take(
            agent_action_id=action or f"limits-{uuid4().hex}", user_id=self.user, limits=allowed
        )

    async def count(self, *where: Any) -> int:
        return (
            await self.session.execute(select(func.count()).select_from(SendSlot).where(*where))
        ).scalar_one()


@pytest_asyncio.fixture
async def slots() -> AsyncIterator[Slots]:
    await dispose_engine()
    async with session_factory() as session:
        now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
        yield Slots(session, now)
        await session.rollback()
    await dispose_engine()


async def test_the_eleventh_in_an_hour_waits_for_the_first_to_leave_the_window(
    slots: Slots,
) -> None:
    await slots.used(1, ago=50 * MINUTE)
    await slots.used(8, ago=10 * MINUTE)
    assert await slots.take(limits(per_hour=10)) is None

    assert await slots.take(limits(per_hour=10)) == LimitReached(
        reason=Reason.USER_HOUR_LIMIT, retry_at=slots.now + 10 * MINUTE
    )


async def test_the_thirty_first_in_a_day(slots: Slots) -> None:
    await slots.used(29, ago=5 * HOUR)
    assert await slots.take(limits(per_hour=10, per_day=30)) is None

    assert await slots.take(limits(per_hour=10, per_day=30)) == LimitReached(
        reason=Reason.USER_DAY_LIMIT, retry_at=slots.now + 19 * HOUR
    )


async def test_the_hundred_and_first_of_all_users(slots: Slots) -> None:
    others = await slots.count(SendSlot.taken_at > slots.now - DAY)
    for _ in range(9):
        await slots.used(11, ago=5 * HOUR, user=f"limits-{uuid4().hex}")
    allowed = limits(per_hour=10, per_day=30, everyone=others + 100)
    assert await slots.take(allowed) is None

    held_back = await slots.take(allowed)
    assert held_back is not None
    assert held_back.reason is Reason.GLOBAL_DAY_LIMIT


async def test_slots_that_left_the_window_do_not_count(slots: Slots) -> None:
    await slots.used(10, ago=61 * MINUTE)
    await slots.used(20, ago=DAY + MINUTE)
    assert await slots.take(limits(per_hour=1, per_day=11)) is None


async def test_the_limit_that_lasts_longest_is_reported(slots: Slots) -> None:
    await slots.used(2, ago=MINUTE)
    held_back = await slots.take(limits(per_hour=2, per_day=2))
    assert held_back == LimitReached(
        reason=Reason.USER_DAY_LIMIT, retry_at=slots.now + DAY - MINUTE
    )


@pytest.mark.parametrize(
    ("zero", "reason"),
    [
        ({"per_hour": 0}, Reason.USER_HOUR_LIMIT),
        ({"per_day": 0}, Reason.USER_DAY_LIMIT),
        ({"everyone": 0}, Reason.GLOBAL_DAY_LIMIT),
    ],
)
async def test_zero_blocks_every_send(
    slots: Slots, zero: dict[str, int], reason: NotSentReasonEnum
) -> None:
    assert await slots.take(limits(**zero)) == LimitReached(reason=reason, retry_at=None)


async def test_one_message_takes_one_slot_however_often_it_is_tried(slots: Slots) -> None:
    action = f"limits-{uuid4().hex}"
    for _ in range(3):
        assert await slots.take(limits(per_hour=1), action) is None
    assert await slots.count(SendSlot.user_id == slots.user) == 1


async def test_a_slot_is_kept_longer_than_any_window_and_then_deleted(slots: Slots) -> None:
    retry_window = type(get_settings().agent_policy).model_fields["HITL_SEND_WINDOW_HOURS"]
    (longest,) = (rule.le for rule in retry_window.metadata if hasattr(rule, "le"))
    assert max(DAY, timedelta(hours=longest)) < KEPT_FOR

    await slots.used(1, ago=KEPT_FOR - MINUTE)
    await slots.used(1, ago=KEPT_FOR + MINUTE)
    assert await slots.take(limits()) is None
    # The younger old one and the new one.
    assert await slots.count(SendSlot.user_id == slots.user) == 2


async def test_two_sends_racing_for_the_last_slot(slots: Slots) -> None:
    user = slots.user

    async def take() -> LimitReached | None:
        async with session_factory() as session:
            held_back = await SendSlotRepository(session=session).take(
                agent_action_id=f"limits-{uuid4().hex}", user_id=user, limits=limits(per_hour=2)
            )
            # Long enough for the others to be waiting for the lock.
            await asyncio.sleep(0.1)
            await session.commit()
            return held_back

    try:
        results = await asyncio.gather(*(take() for _ in range(5)))
        assert results.count(None) == 2
    finally:
        async with session_factory() as session:
            await session.execute(delete(SendSlot).where(SendSlot.user_id == user))
            await session.commit()


# ---------------------------------------------------------------------------
# In the app
# ---------------------------------------------------------------------------


@pytest.fixture
def set_limits(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    def change(**values: int) -> None:
        for name, value in values.items():
            monkeypatch.setattr(get_settings().send_limits, f"SEND_LIMIT_{name}", value)

    return change


class Mail:
    """One user who asks for messages and decides on their cards."""

    def __init__(self, client: AsyncClient, user: dict) -> None:
        self._client = client
        self.user = user
        self.sent: list[dict[str, Any]] = []
        self.decisions: list[Any] = []

    async def ask(self) -> tuple[str, str]:
        """A new chat with a card in it: the chat's id and the approval's."""

        response = await self._client.post(
            "/api/v1/conversations", json={"title": "Limits"}, headers=self.user["headers"]
        )
        chat = str(response.json()["data"]["id"])
        self.decisions[:] = [send_decision()]
        approval = await start_pending_send(self._client, user=self.user, conversation_id=chat)
        self.decisions[:] = [final_decision()]
        return chat, str(approval["approval_id"])

    async def post(self, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        response = await self._client.post(
            f"/api/v1/approvals/{path}", json=body, headers=self.user["headers"]
        )
        assert response.status_code == 200, response.text
        return dict(response.json()["data"])

    async def decide(self, approval_id: str, decision: str = "approve") -> dict[str, Any]:
        return await self.post(approval_id, {"decision": decision})

    async def retry(self, approval_id: str) -> dict[str, Any]:
        return await self.post(f"{approval_id}/resume")

    async def reloaded(self, chat: str) -> dict[str, Any]:
        response = await self._client.get(
            f"/api/v1/conversations/{chat}/messages", headers=self.user["headers"]
        )
        (card,) = (
            message["metadata"]["approval"]
            for message in response.json()["data"]["items"]
            if message["metadata"].get("approval")
        )
        return dict(card)

    async def slots(self) -> int:
        async with session_factory() as session:
            return (
                await session.execute(
                    select(func.count())
                    .select_from(SendSlot)
                    .where(SendSlot.user_id == str(self.user["user_id"]))
                )
            ).scalar_one()


@pytest_asyncio.fixture
async def mail(e2e_client: AsyncClient, registered_user: dict) -> AsyncIterator[Mail]:
    mail = Mail(e2e_client, registered_user)
    async with legal_agent_may_send():
        with scripted_boundaries(mail.decisions, mail.sent):
            yield mail


async def test_a_message_over_the_limit_is_held_back_and_can_be_sent_later(
    mail: Mail, set_limits: Callable[..., None], caplog: pytest.LogCaptureFixture
) -> None:
    set_limits(USER_PER_HOUR=1)
    _, first = await mail.ask()
    assert (await mail.decide(first))["send_outcome"] == "sent"

    chat, second = await mail.ask()
    with caplog.at_level(logging.DEBUG):
        answer = await mail.decide(second)
    assert (answer["resume_status"], answer["send_outcome"]) == ("failed", "not_sent")
    assert answer["not_sent_reason"] == "user_hour_limit"
    assert answer["retry_at"] is not None
    assert answer["can_retry"] is True

    # Kept: a reloaded chat says the same.
    card = await mail.reloaded(chat)
    for field in ("send_outcome", "not_sent_reason", "can_retry"):
        assert card[field] == answer[field]
    assert datetime.fromisoformat(card["retry_at"]) == datetime.fromisoformat(answer["retry_at"])

    # A retry too early changes nothing.
    assert (await mail.retry(second))["not_sent_reason"] == "user_hour_limit"
    assert len(mail.sent) == 1
    assert await mail.slots() == 1

    set_limits(USER_PER_HOUR=2)
    answer = await mail.retry(second)
    assert (answer["resume_status"], answer["send_outcome"]) == ("completed", "sent")
    assert answer.get("not_sent_reason") is None
    assert answer.get("retry_at") is None
    assert (await mail.reloaded(chat)).get("not_sent_reason") is None
    assert len(mail.sent) == 2
    assert await mail.slots() == 2

    logged = "\n".join(str(record.__dict__) for record in caplog.records)
    assert "held back" in logged
    for value in DRAFT.values():
        assert value not in logged


@pytest.mark.parametrize(
    ("error", "outcome", "kept"),
    [
        (MCPToolCallError("scripted", outcome=MCPCallOutcome.NOT_SENT), "not_sent", 0),
        (MCPToolCallError("scripted", outcome=MCPCallOutcome.FAILED), "refused", 0),
        (MCPOutcomeUnknownError("scripted"), "unknown", 1),
        (MCPToolCallError("scripted"), "unknown", 1),
    ],
    ids=["not_sent", "refused", "unknown", "unclear"],
)
async def test_only_a_message_that_surely_did_not_go_out_gives_its_slot_back(
    mail: Mail, error: Exception, outcome: str, kept: int
) -> None:
    during: list[int] = []

    async def call_tool(self: MCPServerRegistry, **_: Any) -> Any:
        during.append(await mail.slots())
        raise error

    _, approval = await mail.ask()
    with patch.object(MCPServerRegistry, "call_tool", call_tool):
        answer = await mail.decide(approval)

    assert answer["send_outcome"] == outcome
    # Committed before the call: a crash during it keeps the slot.
    assert during == [1]
    assert await mail.slots() == kept
    # Its own failure, not a limit.
    assert answer.get("not_sent_reason") is None


async def test_nothing_is_sent_when_the_sends_cannot_be_counted(
    mail: Mail, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat, approval = await mail.ask()
    monkeypatch.setattr(send_slot, "_LOCK_TIMEOUT", "100ms")

    async with session_factory() as other:
        await other.execute(select(func.pg_advisory_xact_lock(send_slot._SLOT_LOCK)))
        answer = await mail.decide(approval)
        await other.rollback()

    assert (answer["send_outcome"], answer["not_sent_reason"], answer.get("retry_at")) == (
        "not_sent",
        "send_count_unavailable",
        None,
    )
    assert (await mail.reloaded(chat))["not_sent_reason"] == "send_count_unavailable"
    assert mail.sent == []
    assert await mail.slots() == 0

    assert (await mail.retry(approval))["send_outcome"] == "sent"
    assert len(mail.sent) == 1


async def test_only_a_call_still_to_be_made_takes_a_slot(
    mail: Mail, set_limits: Callable[..., None]
) -> None:
    # A rejection sends nothing.
    set_limits(USER_PER_HOUR=0)
    _, rejected = await mail.ask()
    assert (await mail.decide(rejected, "reject"))["resume_status"] == "completed"
    assert await mail.slots() == 0

    # Sent, but the turn did not finish.
    set_limits(USER_PER_HOUR=1)
    _, approval = await mail.ask()
    with patch.object(AIOrchestrator, "resume", side_effect=RuntimeError("scripted")):
        answer = await mail.decide(approval)
    assert (answer["resume_status"], answer["send_outcome"]) == ("failed", "sent")

    # Finishing it uses the stored result, so a full limit is no obstacle.
    answer = await mail.retry(approval)
    assert (answer["resume_status"], answer["send_outcome"]) == ("completed", "sent")
    assert len(mail.sent) == 1
    assert await mail.slots() == 1


async def test_deleting_the_chat_does_not_free_its_slot(
    mail: Mail, e2e_client: AsyncClient, register_user: Callable[[], Awaitable[dict]]
) -> None:
    chat, approval = await mail.ask()
    assert (await mail.decide(approval))["send_outcome"] == "sent"
    response = await e2e_client.delete(
        f"/api/v1/conversations/{chat}", headers=mail.user["headers"]
    )
    assert response.status_code in (200, 204), response.text
    assert await mail.slots() == 1

    # Someone else's limits are their own.
    other = Mail(e2e_client, await register_user())
    assert await other.slots() == 0


async def test_the_slot_belongs_to_the_action_and_holds_no_text(mail: Mail) -> None:
    _, approval = await mail.ask()
    await mail.decide(approval)
    action = await fetch_action(approval)
    async with session_factory() as session:
        slot = await session.get(SendSlot, action.id)
    assert slot is not None
    assert {column.name for column in SendSlot.__table__.columns} == {
        "agent_action_id",
        "user_id",
        "taken_at",
    }


async def test_the_migration_both_ways() -> None:
    """In one transaction that is rolled back, so the test database keeps its schema."""

    await admin_engine.dispose()
    revision = importlib.import_module(REVISION)

    def both_ways(connection: Connection) -> None:
        connection.execute(text("set local lock_timeout = '5s'"))
        assert inspect(connection).has_table("send_slots")
        with Operations.context(MigrationContext.configure(connection)):
            revision.downgrade()
            assert not inspect(connection).has_table("send_slots")
            revision.upgrade()
        assert inspect(connection).has_table("send_slots")

    async with admin_engine.connect() as connection:
        await connection.run_sync(both_ways)
        await connection.rollback()
    await admin_engine.dispose()
