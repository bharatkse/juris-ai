"""
E2E: which saved agent state the cleanup deletes, on the real tables: what
proves that a run belongs to a deleted conversation, the confirmation of the
first run, failures halfway, and the migration both ways.

No API or LLM here: the rows are written directly, and every cleanup is limited
to this test's conversations (deletion_helpers.Scope).
"""

from __future__ import annotations

import importlib
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, text

import adapters.persistence.sqlalchemy.migrations.enum_labels  # noqa: F401 -- registers the operations
from adapters.persistence.sqlalchemy.models.agent_action import AgentAction
from adapters.persistence.sqlalchemy.models.approval import Approval
from adapters.persistence.sqlalchemy.models.conversation import Conversation
from adapters.persistence.sqlalchemy.models.message import Message
from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.repositories.agent_run import AgentRunRepository
from adapters.persistence.sqlalchemy.session import (
    admin_engine,
    dispose_engine,
    session_factory,
)
from application.services.agent_runs import AgentRunTracker
from application.services.agent_state_cleanup import AgentStateCleanup, CleanupRefusedError
from core.enums import (
    ActionTypeEnum,
    ActorTypeEnum,
    AgentActionStatusEnum,
    ApprovalStatusEnum,
    MessageRoleEnum,
)
from core.exceptions.httpx import ConversationDeletedError
from tests.e2e.deletion_helpers import (
    Scope,
    has_state,
    pass_time_limit,
    runs_of,
    scoped,
    set_run,
    state_rows,
    write_late,
)
from tests.unit.factories.user import UserFactory
from wiring.cli.agent_state_cleanup import run as cli

REVISION = (
    "adapters.persistence.sqlalchemy.migrations.versions."
    "3968238d7f48_add_agent_runs_and_cancelled_approvals"
)


@pytest_asyncio.fixture
async def scope() -> AsyncIterator[Scope]:
    await dispose_engine()
    async with scoped() as scope:
        yield scope


class Rows:
    """Users, conversations and runs of this test."""

    def __init__(self, scope: Scope) -> None:
        self._scope = scope

    async def user(self) -> str:
        user: User = UserFactory.build(
            email=f"cleanup-{uuid.uuid4().hex}@example.com", phone_number=None
        )
        async with session_factory() as session:
            session.add(user)
            await session.commit()
            return user.id

    async def conversation(self, user_id: str, *, deleted: bool = True) -> str:
        conversation = Conversation(user_id=user_id, title="Cleanup")
        if deleted:
            conversation.archive()
        async with session_factory() as session:
            session.add(conversation)
            await session.commit()
        self._scope.ids.add(conversation.id)
        return conversation.id

    async def message(self, conversation_id: str, request_id: uuid.UUID) -> str:
        message = Message(
            conversation_id=conversation_id,
            request_id=request_id,
            role=MessageRoleEnum.USER,
            content="A question.",
        )
        async with session_factory() as session:
            session.add(message)
            await session.commit()
        return message.id

    async def cancelled_approval(self, conversation_id: str, user_id: str) -> str:
        request_id = uuid.uuid4()
        message_id = await self.message(conversation_id, request_id)
        async with session_factory() as session:
            action = AgentAction(
                message_id=message_id,
                execution_id=uuid.uuid4().hex,
                thread_id=str(request_id),
                user_id=user_id,
                tenant_id=user_id,
                actor_type=ActorTypeEnum.AGENT,
                agent_id="legal",
                action_type=ActionTypeEnum.SEND,
                parameters={},
                reason="A test.",
                status=AgentActionStatusEnum.EXPIRED,
                fingerprint=uuid.uuid4().hex,
            )
            session.add(action)
            await session.flush()
            approval = Approval(
                agent_action_id=action.id,
                status=ApprovalStatusEnum.CANCELLED,
                requested_by=user_id,
                expires_at=datetime.now(UTC),
            )
            session.add(approval)
            await session.commit()
            return approval.id

    async def state(self, thread_id: str, *, hours_ago: float = 24) -> str:
        """One row in each of LangGraph's tables."""

        written = (datetime.now(UTC) - timedelta(hours=hours_ago)).isoformat()
        async with session_factory() as session:
            for statement in (
                "insert into checkpoints (thread_id, checkpoint_id, checkpoint)"
                " values (:id, '1', jsonb_build_object('ts', cast(:ts as text)))",
                "insert into checkpoint_blobs (thread_id, channel, version, type)"
                " values (:id, 'c', :ts, 'empty')",
            ):
                await session.execute(text(statement), {"id": thread_id, "ts": written})
            await session.commit()
        await write_late(thread_id)
        return thread_id

    async def run(self, conversation_id: str, user_id: str) -> str:
        """An ended run with its record and its state."""

        thread_id = str(uuid.uuid4())
        async with session_factory() as session:
            assert await AgentRunRepository(session=session).start(
                thread_id=thread_id,
                conversation_id=conversation_id,
                user_id=user_id,
                active_until=datetime.now(UTC) + timedelta(minutes=5),
            )
            await AgentRunRepository(session=session).end(
                thread_id=thread_id, now=datetime.now(UTC)
            )
            await session.commit()
        return await self.state(thread_id)


@pytest.fixture
def rows(scope: Scope) -> Rows:
    return Rows(scope)


FULL = {"checkpoints": 1, "checkpoint_blobs": 1, "checkpoint_writes": 1}
EMPTY = dict.fromkeys(FULL, 0)


@pytest.mark.asyncio
async def test_nothing_is_deleted_until_the_first_run_is_confirmed(
    scope: Scope, rows: Rows, capsys: pytest.CaptureFixture[str]
) -> None:
    user = await rows.user()
    thread = await rows.run(await rows.conversation(user), user)
    cleanup = scope.cleanup()
    database = "the-database"

    await cleanup.confirm_new_database()  # not a new one
    assert not await cleanup.run()
    assert await cli([], cleanup=cleanup, database=database) == 0
    assert "Nothing was changed." in capsys.readouterr().out
    for answer in ("", "yes", "another-database"):
        assert (
            await cli(["--confirm"], cleanup=cleanup, database=database, ask=lambda _q, a=answer: a)
            == 1
        )
    assert await state_rows(thread) == FULL
    assert not await cleanup.is_confirmed()

    # Another run turned up between looking and confirming.
    shown = await cleanup.plan()
    later = await rows.run(await rows.conversation(user), user)
    with pytest.raises(CleanupRefusedError, match="changed"):
        await cleanup.confirm(shown=shown, confirmed_by="test")
    assert await state_rows(thread, later) == dict.fromkeys(FULL, 2)

    assert (
        await cli(
            ["--confirm", "--by", "me"], cleanup=cleanup, database=database, ask=lambda _q: database
        )
        == 0
    )
    output = capsys.readouterr().out
    assert "2 runs (2 checkpoints, 2 checkpoint_blobs, 2 checkpoint_writes)" in output
    assert await state_rows(thread, later) == EMPTY

    # From then on it is automatic, and there is no first run any more.
    third = await rows.run(await rows.conversation(user), user)
    with pytest.raises(CleanupRefusedError, match="already"):
        await cleanup.confirm(shown=await cleanup.plan(), confirmed_by="test")
    assert await cleanup.run() == {"deleted": 1}
    assert await state_rows(third) == EMPTY


@pytest.mark.asyncio
async def test_a_first_run_with_a_failure_is_not_confirmed(
    scope: Scope, rows: Rows, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await rows.user()
    await rows.run(await rows.conversation(user), user)
    cleanup = scope.cleanup()

    async def fails(self: Any, _thread_id: str) -> int:
        raise RuntimeError("no")

    monkeypatch.setattr(AgentRunRepository, "delete_state", fails)
    with pytest.raises(CleanupRefusedError, match="1 runs failed"):
        await cleanup.confirm(shown=await cleanup.plan(), confirmed_by="test")
    assert not await cleanup.is_confirmed()


@pytest.mark.asyncio
async def test_only_an_empty_database_starts_enabled(scope: Scope) -> None:
    """Temporary tables stand in for an empty database: they hide the real ones."""

    async with session_factory() as session:
        repository = AgentRunRepository(session=session)
        assert await repository.is_new_database() is False
        for name in (
            "conversations",
            "agent_runs",
            "checkpoints",
            "checkpoint_blobs",
            "checkpoint_writes",
        ):
            await session.execute(text(f"create temp table {name} (id int) on commit drop"))
        assert await repository.is_new_database() is True
        await session.execute(text("insert into pg_temp.checkpoint_writes values (1)"))
        assert await repository.is_new_database() is False
        await session.rollback()


@pytest.mark.asyncio
async def test_a_run_without_a_record_needs_one_matching_conversation(
    scope: Scope, rows: Rows
) -> None:
    user, other = await rows.user(), await rows.user()
    deleted, kept = await rows.conversation(user), await rows.conversation(user, deleted=False)
    others = await rows.conversation(other)

    async def saved(*conversations: str, suffix: str = "") -> str:
        request_id = uuid.uuid4()
        for conversation in conversations:
            await rows.message(conversation, request_id)
        return await rows.state(f"{request_id}{suffix}")

    matched = await saved(deleted)
    retry = await saved(deleted, suffix=":guardrail-retry-1")
    of_kept = await saved(kept)
    unclear = {
        await saved(),  # nothing knows this request
        await saved(deleted, others),  # two conversations, two users
        await saved(deleted, await rows.conversation(user)),  # two conversations
        await saved(deleted, suffix=":something-else"),
        await rows.state(f"not-a-request-{uuid.uuid4().hex}"),
    }

    # Unclear runs belong to no conversation, so only the whole plan has them.
    everything = await AgentStateCleanup(
        session_factory=session_factory,
        lock=scope.cleanup()._lock,
        run_limit_s=360,
        name=scope.name,
    ).plan()
    assert unclear <= {run.thread_id for run in everything.unclear}
    plan = await scope.cleanup().plan()
    assert {run.thread_id for run in plan.delete} == {matched, retry}
    assert {run.thread_id for run in plan.keep} == {of_kept}
    assert plan.rows == dict.fromkeys(FULL, 2)

    await scope.confirm()
    assert await scope.cleanup().run() == {"deleted": 2}
    assert await state_rows(matched, retry) == EMPTY
    assert await state_rows(of_kept, *unclear) == dict.fromkeys(FULL, 6)


@pytest.mark.asyncio
async def test_a_record_for_another_users_conversation_is_unclear(scope: Scope, rows: Rows) -> None:
    user, other = await rows.user(), await rows.user()
    thread = await rows.run(await rows.conversation(user), other)

    assert [run.thread_id for run in (await scope.cleanup().plan()).unclear] == [thread]
    await scope.confirm()
    assert not await scope.cleanup().run()
    assert await state_rows(thread) == FULL


@pytest.mark.asyncio
async def test_a_recent_run_without_a_record_may_still_be_running(scope: Scope, rows: Rows) -> None:
    request_id = uuid.uuid4()
    conversation = await rows.conversation(await rows.user())
    await rows.message(conversation, request_id)
    thread = await rows.state(str(request_id), hours_ago=0)
    await scope.confirm()

    assert [run.thread_id for run in (await scope.cleanup().plan()).wait] == [thread]
    assert not await scope.cleanup().run()
    assert await state_rows(thread) == FULL
    # It got its record, so it is found without a match from now on.
    await pass_time_limit(thread)
    assert await scope.cleanup().run() == {"deleted": 1}


@pytest.mark.asyncio
async def test_every_run_of_an_account_goes_and_of_a_missing_conversation(
    scope: Scope, rows: Rows
) -> None:
    """Failed turns and retries too: each is a run with a record, no message needed."""

    user = await rows.user()
    conversations = [await rows.conversation(user) for _ in range(3)]
    threads = [await rows.run(c, user) for c in conversations for _ in range(2)]
    missing = f"conv_{uuid.uuid4().hex}"  # the account's rows are gone altogether
    scope.ids.add(missing)
    threads.append(await rows.run(missing, user))
    await scope.confirm()

    assert await scope.cleanup().run() == {"deleted": 7}

    assert await state_rows(*threads) == EMPTY
    for thread in threads:
        await pass_time_limit(thread)
    assert await scope.cleanup().run() == {"finished": 7}
    assert not await scope.cleanup().run()


@pytest.mark.asyncio
async def test_a_cleanup_that_stops_halfway_is_finished_by_the_next(
    scope: Scope, rows: Rows, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await rows.user()
    conversation = await rows.conversation(user)
    broken, fine = await rows.run(conversation, user), await rows.run(conversation, user)
    await scope.confirm()
    delete_state = AgentRunRepository.delete_state

    async def stops_before_the_commit(self: AgentRunRepository, thread_id: str) -> int:
        count = await delete_state(self, thread_id)
        if thread_id == broken:
            raise ConnectionError("the database went away")
        return count

    with monkeypatch.context() as patched:
        patched.setattr(AgentRunRepository, "delete_state", stops_before_the_commit)
        assert await scope.cleanup().run() == {"failed": 1, "deleted": 1}
    # All of a run's state or none of it.
    assert await state_rows(broken) == FULL
    assert await state_rows(fine) == EMPTY

    assert await scope.cleanup().run() == {"deleted": 1}
    assert await state_rows(broken) == EMPTY


@pytest.mark.asyncio
async def test_only_one_cleanup_runs_at_a_time(scope: Scope, rows: Rows) -> None:
    user = await rows.user()
    thread = await rows.run(await rows.conversation(user), user)
    await scope.confirm()

    async with scope.cleanup()._lock.hold(scope.name) as held:
        assert held
        assert await scope.cleanup().run() is None
        assert await state_rows(thread) == FULL
    assert await scope.cleanup().run() == {"deleted": 1}


@pytest.mark.asyncio
async def test_a_dead_workers_run_is_cleaned_after_its_time_limit(scope: Scope, rows: Rows) -> None:
    user = await rows.user()
    thread = await rows.run(await rows.conversation(user), user)
    await set_run(thread, ended_at=None)
    await scope.confirm()

    assert not await scope.cleanup().run()
    assert await state_rows(thread) == FULL
    await pass_time_limit(thread)
    assert await scope.cleanup().run() == {"deleted": 1}


@pytest.mark.asyncio
async def test_a_restored_conversation_keeps_the_state_it_still_has(
    scope: Scope, rows: Rows
) -> None:
    user = await rows.user()
    conversation = await rows.conversation(user)
    cleaned = await rows.run(conversation, user)
    await scope.confirm()
    assert await scope.cleanup().run() == {"deleted": 1}
    not_yet = await rows.run(conversation, user)

    async with session_factory() as session:
        restored = await session.get(Conversation, conversation)
        assert restored is not None
        restored.deleted_at = None
        await session.commit()
    await write_late(cleaned)
    await pass_time_limit(cleaned)
    await pass_time_limit(not_yet)

    assert not await scope.cleanup().run()
    assert await has_state(cleaned)
    assert await state_rows(not_yet) == FULL


@pytest.mark.asyncio
async def test_a_run_whose_state_was_deleted_cannot_start_again(scope: Scope, rows: Rows) -> None:
    """A second attempt with the same thread, also after a restore."""

    user = await rows.user()
    conversation = await rows.conversation(user, deleted=False)
    thread = await rows.run(conversation, user)
    await set_run(thread, state_deleted_at=datetime.now(UTC))
    tracker = AgentRunTracker(session_factory=session_factory)

    with pytest.raises(ConversationDeletedError):
        async with tracker.track(
            thread_id=thread, conversation_id=conversation, user_id=user, limit_s=1
        ):
            pytest.fail("it ran")
    (run,) = await runs_of(conversation)
    assert run.ended_at is not None


@pytest.mark.asyncio
async def test_the_migration_both_ways_keeps_a_cancelled_approval_unsendable(
    scope: Scope, rows: Rows
) -> None:
    """In one transaction that is rolled back, so the test database keeps its schema."""

    await admin_engine.dispose()
    user = await rows.user()
    conversation = await rows.conversation(user)
    revision = importlib.import_module(REVISION)
    approval = await rows.cancelled_approval(conversation, user)

    def labels(connection: Connection) -> list[str]:
        return list(
            connection.scalars(
                text("select enumlabel from pg_enum where enumtypid = 'approval_status'::regtype")
            )
        )

    def statuses(connection: Connection) -> tuple[str, str]:
        row = connection.execute(
            text(
                "select p.status::text, a.status::text from approvals p"
                " join agent_actions a on a.id = p.agent_action_id where p.id = :id"
            ),
            {"id": approval},
        ).one()
        return row[0], row[1]

    def both_ways(connection: Connection) -> None:
        connection.execute(text("set local lock_timeout = '5s'"))
        assert statuses(connection) == ("CANCELLED", "EXPIRED")

        with Operations.context(MigrationContext.configure(connection)):
            revision.downgrade()
            assert "CANCELLED" not in labels(connection)
            # The old code neither resumes an expired approval nor claims an
            # expired action.
            assert statuses(connection) == ("EXPIRED", "EXPIRED")
            assert connection.scalar(text("select to_regclass('agent_runs')")) is None

            revision.upgrade()
            assert "CANCELLED" in labels(connection)
            assert statuses(connection) == ("EXPIRED", "EXPIRED")

    async with admin_engine.connect() as connection:
        await connection.run_sync(both_ways)
        await connection.rollback()
        # Unchanged.
        assert await connection.scalar(text("select to_regclass('agent_runs')")) is not None
    await admin_engine.dispose()
