"""Erasing, changing keys, and the commands that check what is stored."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from harness import AuditDatabase, running_gateway
from juris_crypto import new_key_line

from mcp_gateway.audit.build import Audit, build_audit, build_operator_engine, build_outbox
from mcp_gateway.audit.keys import load_audit_keys
from mcp_gateway.audit.outbox import Outbox
from mcp_gateway.audit.records import Event, Kind, Record
from mcp_gateway.audit.rotate import rotate
from mcp_gateway.audit.sealing import recipient_hashes, seal_event
from mcp_gateway.config import GatewaySettings

OLD = timedelta(days=30, minutes=1)
RECENT = timedelta(days=29, hours=23)


def _values(audit: AuditDatabase, directory: Path, **changes: Any) -> dict[str, Any]:
    return {
        "ENVIRONMENT": "testing",
        "JWKS_URL": "http://unused/jwks.json",
        "AUDIT_SAVE_TIMEOUT_S": 5,
        **audit.settings(directory),
        **changes,
    }


class Stack:
    """The audit's parts, without the gateway around them."""

    def __init__(self, database: AuditDatabase, settings: GatewaySettings) -> None:
        self.database = database
        self.settings = settings
        self.keys = load_audit_keys(settings)
        self.audit: Audit = build_audit(settings)
        self.outbox: Outbox = build_outbox(settings, self.keys)

    def call(self, *, age: timedelta, to: str = "ann@example.com") -> tuple[Record, Record]:
        """What the recorder makes of one call received that long ago."""

        call_id, at = uuid.uuid4().hex, datetime.now(UTC) - age
        event = Event(
            id=f"{call_id}.received",
            kind=Kind.RECEIVED,
            call_id=call_id,
            occurred_at=at,
            received_at=at,
            user_id="user-1",
            tool="send",
        )
        finished = {
            "id": f"{call_id}.finished",
            "kind": Kind.FINISHED,
            "occurred_at": at + timedelta(seconds=1),
            "outcome": "completed",
        }
        values = {name: getattr(event, name) for name in Event.__dataclass_fields__}
        return (
            self._seal(event, {"arguments": {"to": to}}, {"to": to}),
            self._seal(Event(**{**values, **finished}), {"result": "sent"}),
        )

    def _seal(
        self, event: Event, content: dict[str, Any], recipients: dict[str, Any] | None = None
    ) -> Record:
        return seal_event(
            event,
            content,
            content_keys=self.keys.content,
            index_keys=self.keys.index,
            recipients=recipients,
        )

    async def store(self, *records: Record) -> None:
        """As if it had been saved at the time: nothing is too old yet."""

        store = self.audit.recorder._store
        kept, store._retention = store._retention, timedelta(days=3650)
        try:
            for record in records:
                await store.save(record)
        finally:
            store._retention = kept

    def with_content(self) -> set[str]:
        """The records that can still be read, or found by recipient."""

        rows = self.database.rows(
            "SELECT record_id FROM {s}.audit_record_keys"
            " UNION SELECT record_id FROM {s}.audit_record_index"
        )
        return {row["record_id"] for row in rows}


@asynccontextmanager
async def _stack(audit: AuditDatabase, directory: Path, **changes: Any) -> AsyncIterator[Stack]:
    stack = Stack(audit, GatewaySettings(**_values(audit, directory, **changes)))
    try:
        yield stack
    finally:
        await stack.audit.recorder.close()
        await stack.audit.operator_engine.dispose()


def _command(audit: AuditDatabase, directory: Path, *arguments: str) -> tuple[int, str]:
    done = subprocess.run(
        [sys.executable, "-m", "mcp_gateway.audit", *arguments],
        env={
            "PATH": os.environ["PATH"],
            "PYTHONPATH": "src",
            **{
                f"MCP_GATEWAY_{name}": str(value)
                for name, value in _values(audit, directory).items()
            },
        },
        capture_output=True,
        text=True,
        timeout=60,
    )
    return done.returncode, done.stdout + done.stderr


# --- Erasing -----------------------------------------------------------------


async def test_both_records_of_a_call_are_erased_together_by_when_it_was_received(
    audit: AuditDatabase, tmp_path: Path
) -> None:
    async with _stack(audit, tmp_path) as stack:
        old, recent = stack.call(age=OLD), stack.call(age=RECENT)
        await stack.store(*old, *recent)
        before = audit.records()
        assert stack.audit.eraser.retention_days is None

        assert await stack.audit.eraser.erase_due()

        assert stack.with_content() == {record.event.id for record in recent}
        rows = audit.records()
        # What stays: every record as it was, and one that says what happened.
        assert rows[:4] == before
        (erased,) = rows[4:]
        assert (erased["kind"], erased["call_id"], erased["reason"]) == (
            "erased",
            old[0].event.call_id,
            "retention",
        )
        assert audit.broken_at() is None
        assert stack.audit.eraser.retention_days == 30

        assert await stack.audit.eraser.erase_due()
        assert len(audit.records()) == 5


async def test_two_processes_erase_a_call_once(audit: AuditDatabase, tmp_path: Path) -> None:
    async with _stack(audit, tmp_path) as first, _stack(audit, tmp_path) as second:
        for _ in range(20):
            await first.store(*first.call(age=OLD))

        await asyncio.gather(*(one.audit.eraser.erase_due() for one in (first, second)))

        assert first.with_content() == set()
        assert [row["kind"] for row in audit.records()[40:]] == ["erased"] * 20
        assert audit.broken_at() is None


async def test_a_late_record_doesnt_bring_content_back(
    audit: AuditDatabase, tmp_path: Path
) -> None:
    async with _stack(audit, tmp_path) as stack:
        received, finished = stack.call(age=OLD)
        await stack.store(received)
        await stack.audit.eraser.erase_due()

        # The outcome waited in the outbox all this time.
        stack.outbox.add(finished, is_outcome=True)
        await stack.audit.recorder.catch_up()

        assert stack.with_content() == set()
        last = audit.records()[-1]
        assert (last["kind"], last["outcome"]) == ("finished", "completed")
        assert (last["ciphertext"], last["content_dropped"]) == (None, True)
        assert audit.broken_at() is None
        assert stack.outbox.entries() == []

    # Nor when the period is made longer afterwards.
    async with _stack(audit, tmp_path, AUDIT_RETENTION_DAYS=90) as stack:
        received, finished = stack.call(age=OLD)
        await stack.store(received)
        async with _stack(audit, tmp_path) as shorter:
            await shorter.audit.eraser.erase_due()
        stack.outbox.add(finished, is_outcome=True)
        await stack.audit.recorder.catch_up()
        assert stack.with_content() == set()


async def test_the_outbox_is_erased_without_the_database(
    audit: AuditDatabase, tmp_path: Path
) -> None:
    async with _stack(audit, tmp_path) as stack:
        old, recent = stack.call(age=OLD), stack.call(age=RECENT)
        for record in (*old, *recent):
            stack.outbox.add(record, is_outcome=False)
        audit.server.sql(f'ALTER DATABASE "{audit.name}" ALLOW_CONNECTIONS false')
        try:
            with pytest.raises(Exception, match="not currently accepting connections"):
                await stack.audit.eraser.erase_due()
        finally:
            audit.server.sql(f'ALTER DATABASE "{audit.name}" ALLOW_CONNECTIONS true')

        waiting = [stack.outbox.read(entry) for entry in stack.outbox.entries()]
        assert [(record.content is None, record.index == ()) for record in waiting] == [
            (True, True),
            (True, True),
            (False, False),
            (False, True),
        ]
        # The database was not reached, so nobody may rely on the period.
        assert stack.audit.eraser.retention_days is None

        await stack.audit.recorder.catch_up()
        assert stack.with_content() == {record.event.id for record in recent}


async def test_an_entry_that_cant_be_erased_makes_the_period_unknown(
    audit: AuditDatabase, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    async with _stack(audit, tmp_path) as stack:
        stack.outbox.add(stack.call(age=OLD)[0], is_outcome=False)
        (entry,) = stack.outbox.entries()
        entry.path.write_bytes(b"damaged")

        assert not await stack.audit.eraser.erase_due()

        assert stack.audit.eraser.retention_days is None
        assert "audit_outbox_not_erased" in caplog.text


async def test_the_gateway_erases_and_reports_its_period(
    audit: AuditDatabase, tmp_path: Path
) -> None:
    async with _stack(audit, tmp_path) as stack:
        await stack.store(*stack.call(age=OLD))
        async with running_gateway(tmp_path, AUDIT_RETENTION_DAYS=30) as gateway:
            async with httpx2.AsyncClient() as client:
                for _ in range(100):
                    body = (await client.get(f"{gateway.origin}/health")).json()
                    if body["audit"]["retention_days"] is not None:
                        break
                    await asyncio.sleep(0.05)
        assert body["audit"]["retention_days"] == 30
        assert stack.with_content() == set()


# --- Changing keys -----------------------------------------------------------


async def test_all_three_keys_can_be_changed(audit: AuditDatabase, tmp_path: Path) -> None:
    async with _stack(audit, tmp_path) as stack:
        calls = [stack.call(age=timedelta(days=n), to=f"u{n}@example.com") for n in range(5)]
        for call in calls:
            await stack.store(*call)

    old = audit.content_keys, audit.index_keys, audit.chain_keys
    audit.content_keys = f"{new_key_line('content-2')}\n{old[0]}"
    audit.index_keys = f"{new_key_line('index-2')}\n{old[1]}"
    audit.chain_keys = f"{new_key_line('chain-2')}\n{old[2]}"
    async with _stack(audit, tmp_path) as stack:
        await stack.store(*stack.call(age=timedelta(0), to="new@example.com"))
        # Found under either key until the records are moved.
        hashes = recipient_hashes("u3@example.com", index_keys=stack.keys.index)
        assert len(hashes) == 2

    code, output = _command(audit, tmp_path, "rotate")
    assert code == 0, output
    assert "10 data keys rewrapped, 5 records indexed again." in output
    assert "No old content key is needed any more." in output
    assert "No old index key is needed any more." in output
    assert "Keep the old chain key 'chain-1': 10 records" in output

    # The old content and index keys are gone; the old chain key must stay.
    audit.content_keys = audit.content_keys.splitlines()[0]
    audit.index_keys = audit.index_keys.splitlines()[0]
    assert _command(audit, tmp_path, "check-keys") == (0, "The loaded keys open every record.\n")
    code, output = _command(audit, tmp_path, "verify")
    assert code == 0, output
    assert audit.open(audit.records()[0])["arguments"] == {"to": "u0@example.com"}
    async with _stack(audit, tmp_path) as stack:
        (current,) = recipient_hashes("u3@example.com", index_keys=stack.keys.index)
    rows = audit.rows("SELECT record_id, digest FROM {s}.audit_record_index")
    found = [row["record_id"] for row in rows if row["digest"] == f"\\x{current.digest.hex()}"]
    assert found == [calls[3][0].event.id]

    audit.chain_keys = audit.chain_keys.splitlines()[0]
    code, output = _command(audit, tmp_path, "verify")
    assert code == 1
    assert "record 1: its chain key 'chain-1' is not loaded" in output


async def test_an_old_key_that_the_outbox_needs_is_reported(
    audit: AuditDatabase, tmp_path: Path
) -> None:
    async with _stack(audit, tmp_path) as stack:
        stack.outbox.add(stack.call(age=timedelta(0))[0], is_outcome=False)
    audit.content_keys = f"{new_key_line('content-2')}\n{audit.content_keys}"
    audit.index_keys = f"{new_key_line('index-2')}\n{audit.index_keys}"

    code, output = _command(audit, tmp_path, "rotate")

    assert code == 0, output
    assert "The old content key 'content-1' is still needed by 1 records" in output
    assert "The old index key 'index-1' is still needed by 1 records" in output


async def test_rotating_while_erasing_leaves_nothing_behind(
    audit: AuditDatabase, tmp_path: Path
) -> None:
    async with _stack(audit, tmp_path) as stack:
        for _ in range(40):
            await stack.store(*stack.call(age=OLD))
    audit.content_keys = f"{new_key_line('content-2')}\n{audit.content_keys}"
    audit.index_keys = f"{new_key_line('index-2')}\n{audit.index_keys}"

    async with _stack(audit, tmp_path) as stack:
        engine = build_operator_engine(stack.settings)
        try:
            report, _ = await asyncio.gather(
                rotate(engine, stack.keys, stack.outbox), stack.audit.eraser.erase_due()
            )
        finally:
            await engine.dispose()
        # Rotation really worked on some of them before they went.
        assert report.reindexed > 0
        assert report.failed == []
        assert stack.with_content() == set()
        assert audit.broken_at() is None


# --- The commands ------------------------------------------------------------


async def test_check_keys_names_a_wrong_and_a_missing_key(
    audit: AuditDatabase, tmp_path: Path
) -> None:
    async with _stack(audit, tmp_path) as stack:
        await stack.store(*stack.call(age=timedelta(0)))
    right = audit.content_keys, audit.index_keys, audit.chain_keys

    audit.content_keys = new_key_line("content-1")
    audit.chain_keys = new_key_line("chain-1")
    code, output = _command(audit, tmp_path, "check-keys")
    assert code == 1
    assert "content key 'content-1': wrong key, 2 records don't open" in output
    assert "chain key 'chain-1': wrong key" in output

    audit.content_keys, audit.chain_keys = right[0], new_key_line("chain-9")
    audit.index_keys = new_key_line("index-1")
    code, output = _command(audit, tmp_path, "check-keys")
    assert code == 1
    assert "chain key 'chain-1': not loaded" in output
    assert "index key 'index-1': wrong key" in output
    assert "content key" not in output


async def test_verify_finds_what_was_done_to_the_records(
    audit: AuditDatabase, tmp_path: Path
) -> None:
    async with _stack(audit, tmp_path) as stack:
        for _ in range(4):
            await stack.store(*stack.call(age=timedelta(0)))
        await stack.store(*stack.call(age=OLD))
        await stack.audit.eraser.erase_due()
    code, output = _command(audit, tmp_path, "verify")
    assert code == 0, output
    assert "11 records, 0 problems, 0 unfinished calls." in output
    head = next(line.split()[1] for line in output.splitlines() if line.startswith("Head: "))

    def tamper(statement: str) -> str:
        """As someone who can switch the trigger off, on a copy."""

        copy = AuditDatabase(
            server=audit.server,
            name=audit.server.create_database(template=audit.name),
            content_keys=audit.content_keys,
            index_keys=audit.index_keys,
            chain_keys=audit.chain_keys,
        )
        audit.server.sql(
            f"SET session_replication_role = replica; {statement.replace('{s}', 'mcp_gateway')}",
            database=copy.name,
        )
        code, output = _command(copy, tmp_path, "verify", "--expect-head", head)
        assert code == 1, output
        return output

    records = "{s}.audit_records"
    output = tamper(f"UPDATE {records} SET user_id = 'x' WHERE sequence = 3")
    assert "record 3: changed" in output
    assert "11 records, 1 problems" in output
    assert "records 4 to 5: missing" in tamper(f"DELETE FROM {records} WHERE sequence IN (4, 5)")
    swapped = tamper(
        f"UPDATE {records} SET sequence = -1 WHERE sequence = 6;"
        f" UPDATE {records} SET sequence = 6 WHERE sequence = 7;"
        f" UPDATE {records} SET sequence = 7 WHERE sequence = -1"
    )
    assert "record 6: doesn't follow the one before it" in swapped
    # Only the head that was kept shows a cut-off end.
    cut = tamper(f"DELETE FROM {records} WHERE sequence = 11")
    assert "record 11: missing, or not the one with the given MAC" in cut
    # The end that was cut off also said that the content was erased.
    assert "record 9: its data key is gone, and nothing says it was erased" in cut
    gone = tamper("DELETE FROM {s}.audit_record_keys WHERE record_id LIKE '%.received'")
    assert gone.count("its data key is gone") == 4


async def test_verify_lists_calls_without_an_outcome(audit: AuditDatabase, tmp_path: Path) -> None:
    async with _stack(audit, tmp_path) as stack:
        lost, waiting, running = (
            stack.call(age=age) for age in (timedelta(hours=1), timedelta(hours=1), timedelta(0))
        )
        await stack.store(lost[0], waiting[0], running[0])
        stack.outbox.add(waiting[1], is_outcome=True)

    code, output = _command(audit, tmp_path, "verify")

    assert code == 0, output
    assert f"UNFINISHED  call {lost[0].event.call_id}" in output
    assert "3 records, 0 problems, 1 unfinished calls." in output
    assert "1 records wait in the outbox." in output
    assert "ann@example.com" not in output


def test_an_unreachable_database_is_an_error_without_its_address(
    audit: AuditDatabase, tmp_path: Path
) -> None:
    broken = AuditDatabase(server=audit.server, name="not_there")

    code, output = _command(broken, tmp_path, "verify")

    assert code == 1
    assert "can't be read" in output
    assert "not_there" not in output
