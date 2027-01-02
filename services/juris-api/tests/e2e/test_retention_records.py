"""
E2E: the chained record of purges and hash conversions, on the real tables: one
row per purge, in its transaction; what a missing key stops; what the check
finds; who may change a row; and the conversion of old compliance hashes with
a real backup.

Records are never removed, also not by tests: the chain in the test database
just grows. Compliance rows are this file's own, by ID.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import subprocess
import sys
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from adapters.observability.metrics import metrics
from adapters.persistence.sqlalchemy.models.compliance_log import ComplianceLog
from adapters.persistence.sqlalchemy.models.retention_record import RetentionRecord
from adapters.persistence.sqlalchemy.session import (
    admin_engine,
    admin_session_factory,
    dispose_engine,
    session_factory,
)
from application.services.agent_state_cleanup import CleanupRefusedError
from application.services.compliance_hash_conversion import (
    ComplianceHashConversion,
    ConversionRefusedError,
)
from application.services.conversation_purge import ConversationPurge
from application.services.retention_log import RetentionLog
from config.settings import get_settings
from core.enums import ActorTypeEnum, ComplianceEventTypeEnum, RetentionRecordKindEnum
from tests.e2e.deletion_helpers import Scope, scoped
from tests.e2e.test_compliance_log_immutability import _delete_created_rows
from tests.e2e.test_conversation_purge import ALL_ROWS, NO_ROWS, Chats, rows_of
from wiring.cli import compliance_hashes, retention_log
from wiring.cli.conversation_purge import run as purge_cli
from wiring.factories.retention import create_compliance_hasher, create_retention_log

pytestmark = pytest.mark.asyncio

BACKEND = Path(__file__).resolve().parents[2]


@pytest_asyncio.fixture
async def scope() -> AsyncIterator[Scope]:
    await dispose_engine()
    await admin_engine.dispose()
    async with scoped() as scope:
        yield scope
    await admin_engine.dispose()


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


@pytest.fixture
def records(scope: Scope) -> RetentionLog:
    log = create_retention_log()
    assert log is not None
    return log


async def _records_of(conversation_id: str) -> list[RetentionRecord]:
    async with session_factory() as session:
        return list(
            await session.scalars(
                select(RetentionRecord).where(RetentionRecord.conversation_id == conversation_id)
            )
        )


# --- purges


async def test_a_purge_leaves_one_record_without_content(
    scope: Scope, chats: Chats, records: RetentionLog, capsys: pytest.CaptureFixture[str]
) -> None:
    user = await chats.user()
    conversation = await chats.chat(user)
    await scope.confirm_purge()

    assert await scope.purge().run() == {"purged": 1}

    (record,) = await _records_of(conversation)
    assert (record.kind, record.user_id) == ("conversation_purged", user)
    assert record.deleted_at is not None and record.deleted_at < record.recorded_at
    assert record.counts["messages"] == ALL_ROWS["messages"]
    assert all(isinstance(count, int) for count in record.counts.values())

    assert await retention_log.run([], records=records) == 0
    output = capsys.readouterr().out
    assert "0 problems" in output
    head = next(line for line in output.splitlines() if line.startswith("Head: "))[6:]
    assert await retention_log.run(["--expect-head", head], records=records) == 0
    # A head that was there once and is not now: rows at the end were cut off.
    beyond = f"{int(head.split(':')[0]) + 1}:{head.split(':')[1]}"
    assert await retention_log.run(["--expect-head", beyond], records=records) == 1
    assert await retention_log.run([], records=None) == 1


async def test_no_record_no_purge(
    scope: Scope, chats: Chats, monkeypatch: pytest.MonkeyPatch
) -> None:
    conversation = await chats.chat(await chats.user())
    await scope.confirm_purge()

    async def fail(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("cannot be recorded")

    with monkeypatch.context() as patch:
        patch.setattr(RetentionLog, "append", fail)
        assert await scope.purge().run() == {"failed": 1}
    assert await rows_of(conversation) == ALL_ROWS
    assert await _records_of(conversation) == []

    assert await scope.purge().run() == {"purged": 1}
    assert len(await _records_of(conversation)) == 1


async def test_without_a_key_nothing_is_purged_and_what_is_due_is_overdue(
    scope: Scope, chats: Chats, overdue: dict[str, int], capsys: pytest.CaptureFixture[str]
) -> None:
    user = await chats.user()
    due = await chats.chat(user)
    await chats.chat(user, days_ago=3)
    await scope.confirm()
    await scope.confirm_purge()
    purge: ConversationPurge = scope.purge(keys=False)

    assert not await purge.run()
    assert overdue["no_key"] == 1
    assert sum(overdue.values()) == 1
    assert await purge.promised_days() is None
    assert await purge_cli([], purge=purge, database="db") == 0
    output = capsys.readouterr().out
    assert "STOPPED: a retention key is missing" in output
    assert "Overdue, no key:      1 conversations" in output
    assert await purge_cli(["--confirm"], purge=purge, database="db", ask=lambda _q: "db") == 1
    with pytest.raises(CleanupRefusedError, match="key is missing"):
        await purge.confirm(shown=await purge.plan(), confirmed_by="test")
    assert await rows_of(due) == ALL_ROWS

    # With the keys back it goes on; it was confirmed all along.
    assert await scope.purge().promised_days() == 30
    assert await scope.purge().run() == {"purged": 1}
    assert await rows_of(due) == NO_ROWS
    assert overdue["no_key"] == 0


async def test_records_added_at_once_make_one_chain(records: RetentionLog) -> None:
    async def add(number: int) -> None:
        async with session_factory() as session:
            await records.append(
                session,
                kind=RetentionRecordKindEnum.CONVERSATION_PURGED,
                counts={"conversations": number},
            )
            await session.commit()

    await asyncio.gather(*(add(number) for number in range(8)))

    async with session_factory() as session:
        assert (await records.verify(session)).problems == []


# --- changes to the records


async def test_nobody_changes_or_removes_a_record(records: RetentionLog) -> None:
    async with session_factory() as session:
        await records.append(
            session, kind=RetentionRecordKindEnum.CONVERSATION_PURGED, counts={"conversations": 1}
        )
        await session.commit()

    for sessions, message in (
        (session_factory, "permission denied"),  # the app's role
        (admin_session_factory, "never changed or removed"),  # the owner
    ):
        for statement in (
            "update retention_records set user_id = 'someone'",
            "delete from retention_records",
            "truncate retention_records",
        ):
            async with sessions() as session:
                with pytest.raises(DBAPIError, match=message):
                    await session.execute(text(statement))
                await session.rollback()


@pytest.mark.parametrize(
    ("statement", "problem"),
    [
        ("update retention_records set user_id = 'someone' where sequence = :n", "changed"),
        ("update retention_records set counts = '{}' where sequence = :n", "changed"),
        ("delete from retention_records where sequence = :n", "missing"),
    ],
)
async def test_the_check_finds_what_someone_with_the_database_changed(
    records: RetentionLog, statement: str, problem: str
) -> None:
    """The trigger is switched off for it, in a transaction that is rolled back."""

    async with admin_session_factory() as session:
        for _ in range(3):
            await records.append(
                session,
                kind=RetentionRecordKindEnum.CONVERSATION_PURGED,
                counts={"conversations": 1},
            )
        last = await session.scalar(text("select max(sequence) from retention_records"))
        await session.execute(
            text("alter table retention_records disable trigger retention_records_append_only")
        )
        await session.execute(text(statement), {"n": last - 1})
        session.expunge_all()

        found = (await records.verify(session)).problems

        await session.rollback()
    assert len(found) == 1
    assert problem in found[0]


async def test_a_downgrade_does_not_lose_records(records: RetentionLog) -> None:
    async with session_factory() as session:
        await records.append(
            session, kind=RetentionRecordKindEnum.CONVERSATION_PURGED, counts={"conversations": 1}
        )
        await session.commit()
        before = await session.scalar(text("select count(*) from retention_records"))

    assert get_settings().database.DB_NAME.endswith("_test")
    done = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "alembic", "downgrade", "7d6c973dc12e"],
        cwd=BACKEND,
        capture_output=True,
        text=True,
    )

    assert done.returncode != 0
    assert "would lose" in done.stderr
    async with session_factory() as session:
        assert await session.scalar(text("select count(*) from retention_records")) == before


# --- the conversion of old hashes


@pytest_asyncio.fixture
async def old_rows(scope: Scope) -> AsyncIterator[list[str]]:
    """Two with plain hashes, one keyed, one without a hash."""

    plain = [hashlib.sha256(message.encode()).hexdigest() for message in ("yes", "no")]
    payloads = (
        (ComplianceEventTypeEnum.REQUEST_RECEIVED, {"message_hash": plain[0], "message_length": 3}),
        (ComplianceEventTypeEnum.RESPONSE_RETURNED, {"content_hash": plain[1], "citations": 0}),
        (
            ComplianceEventTypeEnum.REQUEST_RECEIVED,
            create_compliance_hasher().of_text("maybe", field="message_hash"),
        ),
        (ComplianceEventTypeEnum.MEMORY_OPERATION, {"operation": "purged_expired", "count": 2}),
    )
    async with session_factory() as session:
        rows = [
            ComplianceLog(
                user_id="user_1",
                tenant_id="user_1",
                actor_type=ActorTypeEnum.USER,
                event_type=event_type,
                payload=payload,
            )
            for event_type, payload in payloads
        ]
        session.add_all(rows)
        await session.commit()
        ids = [row.id for row in rows]
    yield ids
    await _delete_created_rows(ids)


@pytest.fixture
def conversion(old_rows: list[str], records: RetentionLog) -> ComplianceHashConversion:
    return ComplianceHashConversion(
        admin_session_factory=admin_session_factory,
        hasher=create_compliance_hasher(),
        records=records,
        only_ids=old_rows,
    )


@pytest.fixture
def postgres_tool() -> Callable[..., list[str]]:
    """pg_dump and pg_restore: of the local container, else (CI) installed."""

    container = ["docker", "exec", "-i", "juris_ai_postgres"]
    found = (
        shutil.which("docker")
        and not subprocess.run([*container, "true"], capture_output=True, check=False).returncode
    )
    return lambda name: [*(container if found else []), name]


@pytest.fixture
def make_backup(tmp_path: Path, postgres_tool: Callable[..., list[str]]) -> Callable[[], Path]:
    def make() -> Path:
        database, path = get_settings().database, tmp_path / "backup.dump"
        command = [
            *postgres_tool("pg_dump"),
            "--format=custom",
            "--table=compliance_log",
            f"--host={'localhost' if postgres_tool('x')[0] == 'docker' else database.DB_HOST}",
            f"--username={database.DB_USER}",
            database.DB_NAME,
        ]
        password = database.DB_PASSWORD or ""
        if command[0] == "docker":
            command[2:2] = ["-e", "PGPASSWORD"]
        with path.open("wb") as file:
            subprocess.run(
                command, stdout=file, check=True, env={**os.environ, "PGPASSWORD": password}
            )
        return path

    return make


async def _rows(ids: list[str]) -> dict[str, tuple[dict, object, object]]:
    async with session_factory() as session:
        rows = await session.scalars(select(ComplianceLog).where(ComplianceLog.id.in_(ids)))
        return {row.id: (row.payload, row.created_at, row.updated_at) for row in rows}


async def test_old_hashes_are_converted_after_a_backup_and_a_confirmation(
    conversion: ComplianceHashConversion,
    old_rows: list[str],
    records: RetentionLog,
    make_backup: Callable[[], Path],
    postgres_tool: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    database = get_settings().database.DB_NAME
    before = await _rows(old_rows)

    def read(path: Path, *, database: str) -> dict[str, str]:
        return compliance_hashes.read_backup(
            path, database=database, pg_restore=postgres_tool("pg_restore")
        )

    async def convert(*arguments: str, answer: str = database) -> int:
        return await compliance_hashes.run(
            arguments,
            conversion=conversion,
            database=database,
            ask=lambda _question: answer,
            backup_rows=read,
        )

    # A look changes nothing, and neither does anything short of a backup and
    # the database's name.
    assert await convert() == 0
    output = capsys.readouterr().out
    assert "2 rows" in output
    assert "REQUEST_RECEIVED: 1" in output and "RESPONSE_RETURNED: 1" in output
    assert await convert("--convert") == 1
    backup = make_backup()
    assert await convert("--convert", "--backup", str(backup), answer="yes") == 1
    assert await _rows(old_rows) == before

    assert await convert("--convert", "--backup", str(backup), "--by", "me") == 0

    after = await _rows(old_rows)
    hasher = create_compliance_hasher()
    first, second, keyed, other = old_rows
    # The same as a message hashed today gets, and nothing else is touched.
    assert after[first][0] == {
        **hasher.of_text("yes", field="message_hash"),
        "message_length": 3,
    }
    assert after[second][0] == {**hasher.of_text("no", field="content_hash"), "citations": 0}
    assert (after[keyed], after[other]) == (before[keyed], before[other])
    assert [row[1:] for row in after.values()] == [before[id_][1:] for id_ in after]
    async with session_factory() as session:
        record = await session.scalar(
            select(RetentionRecord).order_by(RetentionRecord.sequence.desc()).limit(1)
        )
        assert record is not None
        assert (record.kind, record.actor) == ("compliance_hashes_converted", "me")
        assert record.counts == {"REQUEST_RECEIVED": 1, "RESPONSE_RETURNED": 1}
        assert (await records.verify(session)).problems == []
    async with admin_session_factory() as session:
        with pytest.raises(DBAPIError, match="compliance_log is immutable"):
            await session.execute(
                text("update compliance_log set payload = '{}' where id = :id"), {"id": first}
            )
        await session.rollback()

    # Once is enough.
    assert await convert("--convert", "--backup", str(backup)) == 0
    assert "nothing to convert" in capsys.readouterr().out


async def test_a_conversion_that_fails_changes_nothing(
    conversion: ComplianceHashConversion,
    old_rows: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = await _rows(old_rows)
    plan = await conversion.plan()
    full = {row.id: " ".join(row.hashes.values()) for row in plan.rows}

    # One row isn't in the backup.
    with pytest.raises(ConversionRefusedError, match="lacks 1"):
        await conversion.convert(
            shown=plan, backup={k: v for k, v in full.items() if k != old_rows[0]}, actor="test"
        )

    async def fail(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("cannot be recorded")

    monkeypatch.setattr(RetentionLog, "append", fail)
    with pytest.raises(RuntimeError):
        await conversion.convert(shown=plan, backup=full, actor="test")

    assert await _rows(old_rows) == before
    # The guard is back too.
    async with admin_session_factory() as session:
        with pytest.raises(DBAPIError, match="compliance_log is immutable"):
            await session.execute(
                text("update compliance_log set payload = '{}' where id = :id"),
                {"id": old_rows[0]},
            )
        await session.rollback()
