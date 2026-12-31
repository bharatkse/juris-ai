"""The chain, the outbox, the roles and the migration, below the HTTP layer."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from harness import AuditDatabase
from juris_crypto import KeyRing, new_key_line, parse_keyring

from mcp_gateway.audit.keys import AuditConfigurationError, load_audit_keys, load_secret
from mcp_gateway.audit.outbox import Outbox, OutboxFullError, UnreadableEntryError
from mcp_gateway.audit.records import Event, Kind, Record
from mcp_gateway.audit.sealing import index_entries, recipient_hashes, seal_event
from mcp_gateway.config import GatewaySettings

LINE_1, LINE_2 = new_key_line("k1"), new_key_line("k2")
KEYS = parse_keyring(LINE_1, purpose="content")
INDEX = parse_keyring(new_key_line("i1"), purpose="index")
WORKER = Path(__file__).parent / "audit_worker.py"


def _record(text: str = "hello", *, at: datetime | None = None, kek: KeyRing = KEYS) -> Record:
    call_id = uuid.uuid4().hex
    at = at or datetime.now(UTC)
    return seal_event(
        Event(
            id=f"{call_id}.received",
            kind=Kind.RECEIVED,
            call_id=call_id,
            occurred_at=at,
            received_at=at,
            user_id="user-1",
        ),
        {"arguments": {"to": text}},
        content_keys=kek,
        index_keys=INDEX,
        recipients={"to": text},
    )


def start_worker(
    settings: dict[str, Any], mode: str, name: str = "-", count: int = 0
) -> subprocess.Popen[str]:
    values = settings | {
        "ENVIRONMENT": "testing",
        "JWKS_URL": "http://unused/jwks.json",
        "AUDIT_SAVE_TIMEOUT_S": 5,
    }
    return subprocess.Popen(
        [sys.executable, str(WORKER), mode, name, str(count)],
        env={
            "PATH": os.environ["PATH"],
            "PYTHONPATH": "src",
            **{f"MCP_GATEWAY_{key}": str(value) for key, value in values.items()},
        },
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def finish(worker: subprocess.Popen[str], *, code: int = 0) -> None:
    output, _ = worker.communicate(timeout=60)
    assert worker.returncode == code, output


# --- The chain ---------------------------------------------------------------


def test_two_processes_with_many_writers_build_one_chain(
    audit: AuditDatabase, tmp_path: Path
) -> None:
    settings = audit.settings(tmp_path)
    workers = [start_worker(settings, "record-together", name, 25) for name in ("a", "b")]
    for worker in workers:
        assert worker.stdout is not None
        assert worker.stdout.readline() == "ready\n"
    for worker in workers:
        assert worker.stdin is not None
        worker.stdin.write("\n")
        worker.stdin.flush()
    for worker in workers:
        finish(worker)

    rows = audit.records()
    assert [row["sequence"] for row in rows] == list(range(1, 101))
    assert audit.broken_at() is None
    # They really wrote at the same time.
    users = [row["user_id"].split("-")[0] for row in rows]
    assert sum(first != second for first, second in zip(users, users[1:], strict=False)) > 5


def test_a_changed_record_breaks_the_chain(audit: AuditDatabase, tmp_path: Path) -> None:
    finish(start_worker(audit.settings(tmp_path), "record", "a", 3))
    assert audit.broken_at() is None

    # Only someone who can switch the trigger off gets this far.
    audit.server.sql(
        "SET session_replication_role = replica;"
        " UPDATE mcp_gateway.audit_records SET outcome = 'failed' WHERE sequence = 4",
        database=audit.name,
    )

    assert audit.broken_at() == 4


# --- The outbox --------------------------------------------------------------


def _outbox(directory: Path, *, kek: KeyRing = KEYS, max_bytes: int = 1_000_000) -> Outbox:
    outbox = Outbox(directory=directory, kek=kek, max_bytes=max_bytes)
    outbox.prepare()
    return outbox


def test_a_process_that_dies_leaves_its_records_to_the_next(
    audit: AuditDatabase, tmp_path: Path
) -> None:
    settings = audit.settings(tmp_path)
    # Nothing listens there.
    settings["AUDIT_DATABASE_URL_FILE"].write_text("postgresql+asyncpg://nobody:x@127.0.0.1:1/x")
    finish(start_worker(settings, "record-and-die", "a", 3), code=-9)
    outbox = tmp_path / "outbox"
    assert len(list(outbox.glob("*.sealed"))) == 6
    # What a crash in the middle of a write leaves.
    (outbox / "half.tmp").write_text("{")

    # The content key is rotated before the next start; the old one still reads.
    audit.content_keys = f"{new_key_line('content-2')}\n{audit.content_keys}"
    settings = audit.settings(tmp_path)
    for replay in [start_worker(settings, "replay") for _ in range(2)]:
        finish(replay)

    rows = audit.records()
    assert [row["user_id"] for row in rows] == ["a-0", "a-0", "a-1", "a-1", "a-2", "a-2"]
    assert [row["kind"] for row in rows] == ["received", "finished"] * 3
    assert audit.open(rows[0])["arguments"] == {"to": "a-0@example.com"}
    assert audit.broken_at() is None
    assert [path.name for path in outbox.iterdir() if path.suffix != ".lock"] == []


def test_replaying_twice_keeps_one_record(audit: AuditDatabase, tmp_path: Path) -> None:
    """A crash after the commit and before the file is gone."""

    kek = parse_keyring(audit.content_keys, purpose="content")
    outbox = _outbox(tmp_path / "outbox", kek=kek)
    record = _record(kek=kek)
    for _ in range(2):
        outbox.add(record, is_outcome=False)
        finish(start_worker(audit.settings(tmp_path), "replay"))
        assert outbox.entries() == []

    assert len(audit.records()) == 1


def test_an_entry_says_when_and_shows_nothing_else(tmp_path: Path) -> None:
    outbox = _outbox(tmp_path)
    now = datetime.now(UTC)
    later, earlier = _record("b", at=now), _record("a", at=now - timedelta(days=2))
    outbox.add(later, is_outcome=False)
    outbox.add(earlier, is_outcome=False)

    entries = outbox.entries()

    assert [outbox.read(entry) for entry in entries] == [earlier, later]
    assert [entry.received_at for entry in entries] == [now - timedelta(days=2), now]
    assert b"user-1" not in entries[0].path.read_bytes()
    assert entries[0].path.stat().st_mode & 0o777 == 0o600


def test_a_changed_renamed_or_unopenable_entry_is_kept_and_reported(tmp_path: Path) -> None:
    outbox = _outbox(tmp_path)
    outbox.add(_record(), is_outcome=False)
    (entry,) = outbox.entries()
    original = entry.path.read_bytes()

    for damaged in (original.replace(b'"version": 1', b'"version": 2'), original[:-20], b"[]"):
        entry.path.write_bytes(damaged)
        with pytest.raises(UnreadableEntryError):
            outbox.read(entry)
    entry.path.write_bytes(original)
    outbox.read(entry)

    with pytest.raises(UnreadableEntryError, match="UnknownKeyError"):
        _outbox(tmp_path, kek=parse_keyring(LINE_2, purpose="content")).read(entry)
    entry.path.rename(entry.path.with_name("9" + entry.path.name[1:]))
    with pytest.raises(UnreadableEntryError, match="DecryptionError"):
        outbox.read(outbox.entries()[0])
    assert len(outbox.entries()) == 1


def test_the_last_space_is_kept_for_outcomes(tmp_path: Path) -> None:
    probe = _outbox(tmp_path / "probe")
    probe.add(_record(), is_outcome=False)
    outbox = _outbox(tmp_path / "outbox", max_bytes=int(probe.entries()[0].size * 3.2))

    outbox.add(_record(), is_outcome=False)
    outbox.add(_record(), is_outcome=False)
    with pytest.raises(OutboxFullError):
        outbox.add(_record(), is_outcome=False)
    outbox.add(_record(), is_outcome=True)
    with pytest.raises(OutboxFullError):
        outbox.add(_record(), is_outcome=True)
    assert len(outbox.entries()) == 3


def test_only_one_replays_at_a_time(tmp_path: Path) -> None:
    first, second = _outbox(tmp_path), _outbox(tmp_path)

    with first.replaying() as mine, second.replaying() as also_mine:
        assert (mine, also_mine) == (True, False)
    with second.replaying() as mine_now:
        assert mine_now


# --- Recipients --------------------------------------------------------------


def test_a_recipient_has_one_hash_however_it_was_written() -> None:
    written = index_entries(
        {"to": "Ann <Ann@Example.com>, bob@example.com", "cc": [" ann@example.com "], "bcc": None},
        index_keys=INDEX,
    )

    (ann,) = recipient_hashes("ANN@example.com", index_keys=INDEX)
    (bob,) = recipient_hashes("bob@example.com", index_keys=INDEX)
    assert {(entry.field, entry.hash) for entry in written} == {
        ("to", ann),
        ("to", bob),
        ("cc", ann),
    }
    (channel,) = index_entries({"channel": "#Legal "}, index_keys=INDEX)
    assert channel.hash in recipient_hashes("#legal", index_keys=INDEX)


# --- Roles and migration -----------------------------------------------------


@pytest.mark.parametrize(
    ("role", "statement", "allowed"),
    [
        ("writer", "SELECT id, sequence, mac FROM {s}.audit_records", True),
        ("writer", "SELECT user_id FROM {s}.audit_records", False),
        ("writer", "SELECT ciphertext FROM {s}.audit_records", False),
        ("writer", "SELECT * FROM {s}.audit_record_keys", False),
        ("writer", "SELECT * FROM {s}.audit_record_index", False),
        ("writer", "UPDATE {s}.audit_records SET outcome = 'x'", False),
        ("writer", "DELETE FROM {s}.audit_record_keys", False),
        ("operator", "SELECT * FROM {s}.audit_records", True),
        ("operator", "UPDATE {s}.audit_record_keys SET key_id = 'x'", True),
        ("operator", "DELETE FROM {s}.audit_record_index", True),
        ("operator", "UPDATE {s}.audit_records SET outcome = 'x'", False),
        ("operator", "DELETE FROM {s}.audit_records", False),
        # Not even the owner.
        ("owner", "UPDATE {s}.audit_records SET outcome = 'x'", False),
        ("owner", "DELETE FROM {s}.audit_records", False),
        ("owner", "TRUNCATE {s}.audit_records CASCADE", False),
    ],
)
def test_each_role_can_do_its_job_and_no_more(
    audit: AuditDatabase, role: str, statement: str, allowed: bool
) -> None:
    prefix = "" if role == "owner" else f"SET ROLE mcp_gateway_{role}; "
    sql = prefix + statement.replace("{s}", "mcp_gateway")

    if allowed:
        audit.server.sql(sql, database=audit.name)
    else:
        with pytest.raises(RuntimeError, match="permission denied|never changed or removed"):
            audit.server.sql(sql, database=audit.name)


def test_the_migration_goes_both_ways_but_never_drops_a_record(
    audit: AuditDatabase, tmp_path: Path
) -> None:
    server, name = audit.server, audit.name
    assert "No new upgrade operations" in server.alembic(name, "check").stdout
    server.alembic(name, "downgrade", "base")
    server.alembic(name, "upgrade", "head")

    finish(start_worker(audit.settings(tmp_path), "record", "a", 1))
    with pytest.raises(RuntimeError, match="Refused: a downgrade would lose 2 audit record"):
        server.alembic(name, "downgrade", "base")
    assert len(audit.records()) == 2


# --- Settings ----------------------------------------------------------------


def _settings(audit: AuditDatabase, directory: Path, **changes: Any) -> GatewaySettings:
    values = {
        "ENVIRONMENT": "testing",
        "JWKS_URL": "http://unused/jwks.json",
        **audit.settings(directory),
        **changes,
    }
    return GatewaySettings(**{name: value for name, value in values.items() if value is not None})


@pytest.mark.parametrize("name", ["CONTENT", "INDEX", "CHAIN"])
def test_no_key_no_start(audit: AuditDatabase, tmp_path: Path, name: str) -> None:
    settings = _settings(audit, tmp_path, **{f"AUDIT_{name}_KEYS_FILE": None})

    with pytest.raises(AuditConfigurationError, match=f"AUDIT_{name}_KEYS_FILE is not set"):
        load_audit_keys(settings)


def test_each_key_must_differ(audit: AuditDatabase, tmp_path: Path) -> None:
    settings = _settings(audit, tmp_path)
    assert settings.AUDIT_CHAIN_KEYS_FILE and settings.AUDIT_INDEX_KEYS_FILE
    settings.AUDIT_CHAIN_KEYS_FILE.write_text(settings.AUDIT_INDEX_KEYS_FILE.read_text())

    with pytest.raises(AuditConfigurationError, match="are the same"):
        load_audit_keys(settings)


@pytest.mark.parametrize("environment", ["development", "testing", "staging", "production"])
def test_a_key_in_a_variable_is_for_development(
    audit: AuditDatabase, tmp_path: Path, environment: str
) -> None:
    settings = _settings(
        audit,
        tmp_path,
        ENVIRONMENT=environment,
        AUDIT_CHAIN_KEYS=audit.chain_keys,
        AUDIT_CHAIN_KEYS_FILE=None,
    )

    if environment in ("development", "testing"):
        assert load_audit_keys(settings).chain.active_id == "chain-1"
    else:
        with pytest.raises(AuditConfigurationError, match="for development only") as caught:
            load_audit_keys(settings)
        assert audit.chain_keys.split()[1] not in str(caught.value)


def test_a_secret_file_that_is_missing_or_empty_is_named(
    audit: AuditDatabase, tmp_path: Path
) -> None:
    settings = _settings(audit, tmp_path)
    file = settings.AUDIT_DATABASE_URL_FILE
    assert file is not None
    file.write_text("\n")
    with pytest.raises(AuditConfigurationError, match="AUDIT_DATABASE_URL_FILE is not set"):
        load_secret(settings, "AUDIT_DATABASE_URL")
    file.unlink()
    with pytest.raises(AuditConfigurationError, match="can't be read"):
        load_secret(settings, "AUDIT_DATABASE_URL")
