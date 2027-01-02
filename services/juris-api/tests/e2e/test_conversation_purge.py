"""
E2E: deleting a conversation for good, on the real tables: what goes and what
stays, when, what it waits for, the confirmation, failures, and the migration
both ways.

Most tests write the rows directly; every purge is limited to this test's
conversations (deletion_helpers.Scope).
"""

from __future__ import annotations

import asyncio
import importlib
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio
from alembic.migration import MigrationContext
from alembic.operations import Operations
from httpx import AsyncClient
from sqlalchemy import Connection, func, select, text, update

import main
from adapters.observability.metrics import metrics
from adapters.persistence.sqlalchemy.models.agent_action import AgentAction
from adapters.persistence.sqlalchemy.models.approval import Approval
from adapters.persistence.sqlalchemy.models.compliance_log import ComplianceLog
from adapters.persistence.sqlalchemy.models.conversation import Conversation
from adapters.persistence.sqlalchemy.models.library import Library
from adapters.persistence.sqlalchemy.models.llm_call_token_usage import LLMCallTokenUsage
from adapters.persistence.sqlalchemy.models.message import Message
from adapters.persistence.sqlalchemy.models.user_memory import UserMemory
from adapters.persistence.sqlalchemy.repositories.agent_run import AgentRunRepository
from adapters.persistence.sqlalchemy.repositories.conversation_purge import (
    ConversationPurgeRepository,
)
from adapters.persistence.sqlalchemy.session import (
    admin_engine,
    dispose_engine,
    session_factory,
)
from application.services.agent_state_cleanup import CleanupRefusedError
from core.enums import MessageRoleEnum
from tests.e2e.deletion_helpers import (
    Scope,
    delete_conversation,
    pass_time_limit,
    runs_of,
    scoped,
    someone_waits_for_a_lock,
)
from tests.e2e.hitl_helpers import (
    approve_then_final_script,
    legal_agent_may_send,
    scripted_boundaries,
    start_pending_send,
)
from tests.e2e.test_agent_state_cleanup import Rows
from wiring.cli.conversation_purge import run as cli

REVISION = (
    "adapters.persistence.sqlalchemy.migrations.versions."
    "7d6c973dc12e_add_conversation_purge_period_and_"
)
ALL_ROWS = {"conversations": 1, "messages": 2, "agent_actions": 1, "approvals": 1, "library": 1}
NO_ROWS = dict.fromkeys(ALL_ROWS, 0)


async def deleted_ago(conversation_id: str, days: float, *, seconds: float = 0) -> None:
    """By the database's clock, like the purge."""

    async with session_factory() as session:
        await session.execute(
            text(
                "update conversations set deleted_at = now()"
                " - make_interval(secs => cast(:secs as double precision)) where id = :id"
            ),
            {"secs": days * 86_400 + seconds, "id": conversation_id},
        )
        await session.commit()


async def rows_of(conversation_id: str) -> dict[str, int]:
    messages = select(Message.id).where(Message.conversation_id == conversation_id)
    actions = select(AgentAction.id).where(AgentAction.message_id.in_(messages))
    async with session_factory() as session:
        return {
            model.__tablename__: await session.scalar(
                select(func.count()).select_from(model).where(condition)
            )
            or 0
            for model, condition in (
                (Conversation, Conversation.id == conversation_id),
                (Message, Message.conversation_id == conversation_id),
                (AgentAction, AgentAction.message_id.in_(messages)),
                (Approval, Approval.agent_action_id.in_(actions)),
                (Library, Library.conversation_id == conversation_id),
            )
        }


class Chats(Rows):
    async def chat(self, user_id: str, *, days_ago: float | None = 31) -> str:
        """A conversation with a row in every table; days_ago None: not deleted."""

        conversation = await self.conversation(user_id, deleted=days_ago is not None)
        await self.cancelled_approval(conversation, user_id)
        async with session_factory() as session:
            question = await session.scalar(
                select(Message.id).where(Message.conversation_id == conversation)
            )
            session.add(
                Message(
                    conversation_id=conversation,
                    parent_message_id=question,
                    request_id=uuid.uuid4(),
                    role=MessageRoleEnum.ASSISTANT,
                    content="An answer.",
                )
            )
            # Not through the model: the database lacks its source types (DB-1).
            await session.execute(
                text(
                    "insert into library (id, conversation_id, source_type, status, created_at,"
                    " updated_at) values (:id, :conversation, 'USER', 'UPLOADED', now(), now())"
                ),
                {"id": f"liby_{uuid.uuid4().hex}", "conversation": conversation},
            )
            await session.commit()
        if days_ago is not None:
            await deleted_ago(conversation, days_ago)
        return conversation


@pytest_asyncio.fixture
async def scope() -> AsyncIterator[Scope]:
    await dispose_engine()
    async with scoped() as scope:
        yield scope


@pytest.fixture
def chats(scope: Scope) -> Chats:
    return Chats(scope)


@pytest.fixture
def overdue(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """What the gauge shows."""

    shown: dict[str, int] = {}
    monkeypatch.setattr(
        metrics,
        "set_overdue_conversations",
        lambda count, *, reason: shown.__setitem__(reason, count),
    )
    return shown


@pytest.mark.asyncio
async def test_a_purge_takes_all_of_a_chat_and_nothing_else(scope: Scope, chats: Chats) -> None:
    user, other = await chats.user(), await chats.user()
    gone = await chats.chat(user)
    kept = await chats.chat(user, days_ago=None)
    others = await chats.chat(other, days_ago=2)
    async with session_factory() as session:
        memory = UserMemory(
            user_id=user,
            kind="preference",
            content="Prefers short answers.",
            content_hash=uuid.uuid4().hex,
            embedding=[0.0] * 384,
            embedding_model="test",
            source_conversation_id=gone,
            source_message_id=await session.scalar(
                select(Message.id).where(Message.conversation_id == gone).limit(1)
            ),
        )
        session.add(memory)
        await session.commit()
    await scope.confirm_purge()
    assert await rows_of(gone) == ALL_ROWS

    assert await scope.purge().run() == {"purged": 1}

    assert await rows_of(gone) == NO_ROWS
    assert await rows_of(kept) == await rows_of(others) == ALL_ROWS
    async with session_factory() as session:
        saved = await session.get(UserMemory, memory.id)
        assert saved is not None
        assert saved.content == "Prefers short answers."
        assert (saved.source_conversation_id, saved.source_message_id) == (None, None)
    assert not await scope.purge().run()


@pytest.mark.asyncio
async def test_a_chat_is_due_after_the_period_not_before(scope: Scope, chats: Chats) -> None:
    user = await chats.user()
    before = await chats.chat(user)
    after = await chats.chat(user)
    await deleted_ago(before, 30, seconds=-60)
    await deleted_ago(after, 30, seconds=1)
    await scope.confirm_purge()

    assert await scope.purge().run() == {"purged": 1}

    assert await rows_of(before) == ALL_ROWS
    assert await rows_of(after) == NO_ROWS


@pytest.mark.asyncio
async def test_nothing_is_purged_until_it_is_confirmed(
    scope: Scope, chats: Chats, capsys: pytest.CaptureFixture[str]
) -> None:
    user = await chats.user()
    first, later = await chats.chat(user), await chats.chat(user, days_ago=3)
    purge, database = scope.purge(), "the-database"

    await purge.confirm_new_database()  # not a new one
    assert not await purge.run()
    assert await cli([], purge=purge, database=database) == 0
    output = capsys.readouterr().out
    assert "Nothing was changed." in output
    assert "Purging:              OFF until it is confirmed" in output
    assert "Would be purged now:  1 conversations (2 messages)" in output
    assert first in output and later not in output
    for answer in ("", "yes", "another-database"):
        assert (
            await cli(["--confirm"], purge=purge, database=database, ask=lambda _q, a=answer: a)
            == 1
        )
    assert await rows_of(first) == ALL_ROWS

    # Another one came due between looking and confirming.
    shown = await purge.plan()
    second = await chats.chat(user)
    with pytest.raises(CleanupRefusedError, match="changed"):
        await purge.confirm(shown=shown, confirmed_by="test")
    assert not (await purge.status()).on

    assert (
        await cli(
            ["--confirm", "--by", "me"], purge=purge, database=database, ask=lambda _q: database
        )
        == 0
    )
    assert "Done: 2 conversations" in capsys.readouterr().out
    assert await rows_of(first) == await rows_of(second) == NO_ROWS
    assert await rows_of(later) == ALL_ROWS

    # Automatic from then on.
    third = await chats.chat(user)
    with pytest.raises(CleanupRefusedError, match="already"):
        await purge.confirm(shown=await purge.plan(), confirmed_by="test")
    assert await purge.run() == {"purged": 1}
    assert await rows_of(third) == NO_ROWS


@pytest.mark.asyncio
async def test_a_shorter_period_stops_the_purge_until_it_is_confirmed(
    scope: Scope, chats: Chats, capsys: pytest.CaptureFixture[str]
) -> None:
    user = await chats.user()
    old, recent = await chats.chat(user, days_ago=61), await chats.chat(user, days_ago=8)
    await scope.confirm()
    await scope.confirm_purge(30)

    # Not even the one that the confirmed period covers.
    week = scope.purge(7)
    assert not await week.run()
    assert await week.promised_days() is None
    assert await rows_of(old) == await rows_of(recent) == ALL_ROWS
    await cli([], purge=week, database="db")
    assert "STOPPED: the period is shorter than the 30 days" in capsys.readouterr().out

    # A longer one needs nothing, and going back to the confirmed one neither.
    assert await scope.purge(60).promised_days() == 60
    assert await scope.purge(60).run() == {"purged": 1}
    assert await scope.purge(30).promised_days() == 30
    assert await rows_of(recent) == ALL_ROWS

    await week.confirm(shown=await week.plan(), confirmed_by="test")
    assert await rows_of(recent) == NO_ROWS
    assert await week.promised_days() == 7


@pytest.mark.asyncio
async def test_an_empty_setting_turns_it_off(scope: Scope, chats: Chats) -> None:
    conversation = await chats.chat(await chats.user())
    await scope.confirm()
    await scope.confirm_purge()
    off = scope.purge(None)

    await off.confirm_new_database()
    assert not await off.run()
    assert await off.promised_days() is None
    with pytest.raises(CleanupRefusedError, match="off"):
        await off.confirm(shown=await off.plan(), confirmed_by="test")
    assert await rows_of(conversation) == ALL_ROWS


@pytest.mark.asyncio
async def test_a_chat_waits_for_what_still_needs_it_and_is_reported_when_stuck(
    scope: Scope, chats: Chats, overdue: dict[str, int], capsys: pytest.CaptureFixture[str]
) -> None:
    user = await chats.user()
    state, old_state, record, sending, files, unknown = [
        await chats.chat(user, days_ago=38) for _ in range(6)
    ]
    not_stuck_yet = await chats.chat(user, days_ago=36)
    await chats.run(state, user)
    await chats.run(not_stuck_yet, user)
    # A run from before agent_runs, found by its request ID.
    request_id = uuid.uuid4()
    await chats.message(old_state, request_id)
    await chats.state(f"{request_id}:guardrail-retry-1")
    # Only the record is left.
    thread = await chats.run(record, user)
    async with session_factory() as session:
        await AgentRunRepository(session=session).delete_state(thread)
        for conversation, age in ((sending, 10), (unknown, 100)):
            await session.execute(
                text(
                    "update agent_actions set status = 'EXECUTING',"
                    " updated_at = now() - make_interval(secs => cast(:age as int))"
                    " where message_id in"
                    " (select id from messages where conversation_id = :id)"
                ),
                {"id": conversation, "age": age},
            )
        await session.execute(
            update(Library).where(Library.conversation_id == files).values(storage_path="a/file")
        )
        await session.commit()
    purge = scope.purge()

    # Reported before purging is confirmed, too.
    assert not await purge.run()
    expected = {
        "agent_state": 2,
        "run_record": 1,
        "sending": 1,
        "stored_files": 1,
        "not_blocked": 1,
        "no_key": 0,
    }
    assert overdue == expected

    await cli([], purge=purge, database="db")
    output = capsys.readouterr().out
    assert "Over 7 days overdue:  6 conversations" in output
    stuck = output.split("Over 7 days overdue:")[1]
    for conversation, reason in (
        (state, "agent state"),
        (old_state, "agent state"),
        (record, "run record"),
        (sending, "send in progress"),
        (files, "stored files"),
        (unknown, "nothing blocks it"),
    ):
        (line,) = (line for line in stuck.splitlines() if conversation in line)
        assert reason in line
    assert not_stuck_yet not in stuck

    # The send nobody knows the outcome of is the only one that doesn't wait.
    await scope.confirm_purge()
    assert await purge.run() == {"purged": 1}
    assert await rows_of(unknown) == NO_ROWS
    for conversation in (state, old_state, record, sending, files, not_stuck_yet):
        assert (await rows_of(conversation))["conversations"] == 1
    await purge.run()
    assert overdue == expected | {"not_blocked": 0, "no_key": 0}
    # Off: nothing is late.
    await scope.purge(None).run()
    assert set(overdue.values()) == {0}


@pytest.mark.asyncio
async def test_one_failing_chat_does_not_stop_the_others(
    scope: Scope,
    chats: Chats,
    overdue: dict[str, int],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    user = await chats.user()
    broken = await chats.chat(user, days_ago=50)  # the oldest, so always first in line
    others = [await chats.chat(user, days_ago=40 - n) for n in range(3)]
    await scope.confirm_purge()
    delete = ConversationPurgeRepository.delete

    async def fails_before_the_commit(
        self: ConversationPurgeRepository, conversation_id: str
    ) -> dict[str, int]:
        rows = await delete(self, conversation_id)
        if conversation_id == broken:
            raise ConnectionError("the database went away")
        return rows

    with monkeypatch.context() as patched:
        patched.setattr(ConversationPurgeRepository, "delete", fails_before_the_commit)
        # In one cycle the next ones still go.
        assert await scope.purge(limit=2).run() == {"failed": 1, "purged": 1}
        # All of it or nothing.
        assert await rows_of(broken) == ALL_ROWS
        # Even with one place per cycle the others get their turn first.
        purge = scope.purge(limit=1)
        assert await purge.run() == {"failed": 1}
        for _ in others[1:]:
            assert await purge.run() == {"purged": 1}
        for conversation in others:
            assert await rows_of(conversation) == NO_ROWS
        assert await purge.run() == {"failed": 1}
        assert overdue["not_blocked"] == 1
    failures = [r for r in caplog.records if "Purging a conversation failed" in r.getMessage()]
    assert {record.conversation_id for record in failures} == {broken}

    assert await purge.run() == {"purged": 1}
    assert await rows_of(broken) == NO_ROWS


@pytest.mark.asyncio
async def test_only_one_process_purges_at_a_time(scope: Scope, chats: Chats) -> None:
    conversation = await chats.chat(await chats.user())
    await scope.confirm_purge()

    async with scope.purge()._lock.hold(scope.purge_name) as held:
        assert held
        assert not await scope.purge().run()
        with pytest.raises(CleanupRefusedError, match="Another process"):
            await scope.purge(7).confirm(shown=await scope.purge(7).plan(), confirmed_by="test")
    assert await rows_of(conversation) == ALL_ROWS

    done = await asyncio.gather(scope.purge().run(), scope.purge().run())
    assert sum(result["purged"] for result in done) == 1
    assert sum(result["failed"] for result in done) == 0
    assert await rows_of(conversation) == NO_ROWS


@pytest.mark.asyncio
async def test_a_chat_brought_back_meanwhile_stays(
    scope: Scope, chats: Chats, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After it was found, and before it was locked."""

    user = await chats.user()
    restored, other = await chats.chat(user), await chats.chat(user)
    await scope.confirm_purge()
    lock = ConversationPurgeRepository.lock

    async def restored_just_before(self: ConversationPurgeRepository, conversation_id: str) -> bool:
        if conversation_id == restored:
            async with session_factory() as session:
                await session.execute(
                    update(Conversation).where(Conversation.id == restored).values(deleted_at=None)
                )
                await session.commit()
        return await lock(self, conversation_id)

    monkeypatch.setattr(ConversationPurgeRepository, "lock", restored_just_before)
    assert await scope.purge().run() == {"purged": 1}
    assert await rows_of(restored) == ALL_ROWS
    assert await rows_of(other) == NO_ROWS


@pytest.mark.asyncio
async def test_a_chat_someone_has_locked_is_left_for_the_next_cycle(
    scope: Scope, chats: Chats
) -> None:
    user = await chats.user()
    locked, other = await chats.chat(user), await chats.chat(user)
    await scope.confirm_purge()

    async with session_factory() as session:
        await session.execute(
            select(Conversation.id).where(Conversation.id == locked).with_for_update()
        )
        assert await asyncio.wait_for(scope.purge().run(), 5) == {"purged": 1}
        await session.rollback()
    assert await rows_of(other) == NO_ROWS
    assert await scope.purge().run() == {"purged": 1}


@pytest.mark.asyncio
async def test_whoever_waits_for_a_chat_during_its_purge_finds_it_gone(
    scope: Scope, chats: Chats, monkeypatch: pytest.MonkeyPatch
) -> None:
    conversation = await chats.chat(await chats.user())
    await scope.confirm_purge()
    delete = ConversationPurgeRepository.delete
    waiting: list[asyncio.Task[Any]] = []

    async def lock_it() -> str | None:
        async with session_factory() as session:
            return await session.scalar(
                select(Conversation.id)
                .where(Conversation.id == conversation)
                .with_for_update(read=True)
            )

    async def delete_while_one_waits(
        self: ConversationPurgeRepository, conversation_id: str
    ) -> dict[str, int]:
        waiting.append(asyncio.create_task(lock_it()))
        await someone_waits_for_a_lock()
        return await delete(self, conversation_id)

    monkeypatch.setattr(ConversationPurgeRepository, "delete", delete_while_one_waits)
    assert await scope.purge().run() == {"purged": 1}
    assert await asyncio.wait_for(waiting[0], 5) is None


async def _kept_records(conversation_id: str) -> list[int]:
    async with session_factory() as session:
        return [
            await session.scalar(
                select(func.count())
                .select_from(model)
                .where(model.conversation_id == conversation_id)
            )
            or 0
            for model in (ComplianceLog, LLMCallTokenUsage)
        ]


async def _clean_until(scope: Scope, conversation_id: str, *, recorded: bool) -> None:
    """Until the state is gone (recorded) or the record too."""

    async with asyncio.timeout(15):
        while (runs := await runs_of(conversation_id)) and not (
            recorded and runs[0].state_deleted_at
        ):
            await scope.cleanup().run()
            await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_a_real_chat_from_delete_to_purge(
    scope: Scope,
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Through the API: a paused send, the delete, both cleanups, and what is left."""

    scope.ids.add(conversation_id)
    async with legal_agent_may_send():
        with scripted_boundaries(approve_then_final_script(), []):
            await start_pending_send(
                e2e_client, user=registered_user, conversation_id=conversation_id
            )
    before = await rows_of(conversation_id)
    assert before["messages"] and before["agent_actions"] == before["approvals"] == 1
    kept = await _kept_records(conversation_id)
    assert kept[0] > 0
    await delete_conversation(e2e_client, conversation_id, registered_user)
    await deleted_ago(conversation_id, 31)
    await scope.confirm()
    await scope.confirm_purge()

    # It waits for the state, then for the record of the run.
    (run,) = await runs_of(conversation_id)
    assert not await scope.purge().run()
    await _clean_until(scope, conversation_id, recorded=True)
    assert [found.blockers for found in (await scope.purge().plan()).waiting] == [("run_record",)]
    assert not await scope.purge().run()
    await pass_time_limit(run.thread_id)
    await _clean_until(scope, conversation_id, recorded=False)

    caplog.clear()
    with caplog.at_level("INFO"):
        assert await scope.purge().run() == {"purged": 1}
    assert await rows_of(conversation_id) == NO_ROWS
    assert await _kept_records(conversation_id) == kept
    (logged,) = (r for r in caplog.records if r.getMessage() == "Conversation purged.")
    assert (logged.conversation_id, logged.rows) == (conversation_id, before)
    response = await e2e_client.get(
        f"/api/v1/conversations/{conversation_id}", headers=registered_user["headers"]
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_the_web_client_is_promised_a_date_only_when_it_holds(
    scope: Scope, e2e_client: AsyncClient, registered_user: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(main.app.state, "conversation_purge", scope.purge(45))

    async def promised() -> int | None:
        response = await e2e_client.get("/api/v1/capabilities", headers=registered_user["headers"])
        return response.json()["data"].get("conversation_purge_days")

    assert await promised() is None
    # Saved agent state would block most chats.
    await scope.confirm_purge(45)
    assert await promised() is None
    await scope.confirm()
    assert await promised() == 45


@pytest.mark.asyncio
async def test_the_migration_both_ways() -> None:
    """In one transaction that is rolled back, so the test database keeps its schema."""

    await admin_engine.dispose()
    revision = importlib.import_module(REVISION)

    def added(connection: Connection) -> set[str]:
        return set(
            connection.scalars(
                text(
                    "select indexname::text from pg_indexes where schemaname = 'public'"
                    " and indexname in ('ix_conversations_deleted_at',"
                    " 'ix_user_memories_source_conversation_id',"
                    " 'ix_user_memories_source_message_id') union all"
                    " select column_name::text from information_schema.columns"
                    " where table_schema = 'public' and table_name = 'cleanup_confirmations'"
                    " and column_name = 'period_days'"
                )
            )
        )

    def both_ways(connection: Connection) -> None:
        connection.execute(text("set local lock_timeout = '5s'"))
        assert len(added(connection)) == 4
        with Operations.context(MigrationContext.configure(connection)):
            revision.downgrade()
            assert added(connection) == set()
            revision.upgrade()
        assert len(added(connection)) == 4

    async with admin_engine.connect() as connection:
        await connection.run_sync(both_ways)
        await connection.rollback()
    await admin_engine.dispose()
