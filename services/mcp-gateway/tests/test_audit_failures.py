"""
The database or the disk is away. Two rules: a write that can't be recorded
isn't made, and one that was made is never reported as anything but what it
was.
"""

from __future__ import annotations

import asyncio
import io
import logging
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

import httpx2
import pytest
from harness import AuditDatabase, Gateway, Upstream, running_gateway
from mcp import MCPError

from mcp_gateway.audit.store import _CHAIN_LOCK
from mcp_gateway.main import configure_logging


async def _call(gateway: Gateway, tool: str) -> str:
    async with gateway.client() as client:
        try:
            await client.call_tool(tool, {"text": "hello"})
        except MCPError as exc:
            return f"{exc.data['outcome']}: {exc.data['reason']}"
    return "ok"


async def _state(gateway: Gateway) -> str:
    async with httpx2.AsyncClient() as client:
        return str((await client.get(f"{gateway.origin}/health")).json()["audit"]["state"])


async def _until(gateway: Gateway, state: str) -> None:
    for _ in range(100):
        if await _state(gateway) == state:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"still {await _state(gateway)}, not {state}")


@contextmanager
def _no_database(audit: AuditDatabase) -> Iterator[None]:
    """Only this test's database: the server is shared by the others."""

    audit.server.sql(f'ALTER DATABASE "{audit.name}" ALLOW_CONNECTIONS false')
    audit.server.sql(
        f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{audit.name}'"
    )
    try:
        yield
    finally:
        audit.server.sql(f'ALTER DATABASE "{audit.name}" ALLOW_CONNECTIONS true')


@contextmanager
def _no_outbox(directory: Path) -> Iterator[None]:
    outbox = directory / "outbox"
    outbox.chmod(0o500)
    try:
        yield
    finally:
        outbox.chmod(0o700)


def _waiting(directory: Path) -> int:
    return len(list((directory / "outbox").glob("*.sealed")))


@asynccontextmanager
async def _gateway(tmp_path: Path, upstream: Upstream | None = None) -> AsyncIterator[Gateway]:
    async with running_gateway(tmp_path, upstream=upstream, AUDIT_SAVE_TIMEOUT_S=0.4) as gateway:
        await _until(gateway, "ok")
        yield gateway


async def test_without_the_database_a_write_is_refused_and_a_read_goes_on(
    tmp_path: Path, audit: AuditDatabase
) -> None:
    async with _gateway(tmp_path) as gateway:
        with _no_database(audit):
            assert await _call(gateway, "send") == "not_sent: audit_unavailable"
            assert gateway.upstream.calls == []

            assert await _call(gateway, "lookup") == "ok"
            assert await _state(gateway) == "degraded"
            assert _waiting(tmp_path) == 4
            # Nothing readable on the disk either.
            for file in (tmp_path / "outbox").glob("*.sealed"):
                assert b"hello" not in file.read_bytes()
                assert b"user-1" not in file.read_bytes()

        await _until(gateway, "ok")
        assert await _call(gateway, "send") == "ok"

    rows = audit.records()
    assert [(row["kind"], row["tool"], row["reason"]) for row in rows] == [
        ("received", "send", None),
        ("finished", "send", "audit_unavailable"),
        ("received", "lookup", None),
        ("finished", "lookup", "ok"),
        ("received", "send", None),
        ("finished", "send", "ok"),
    ]
    # When it happened is kept apart from when it was finally recorded.
    assert all(row["occurred_at"] <= row["recorded_at"] for row in rows)
    assert rows[3]["occurred_at"] < rows[0]["recorded_at"]
    assert audit.open(rows[2])["arguments"] == {"text": "hello"}
    assert audit.broken_at() is None
    assert _waiting(tmp_path) == 0


async def test_a_database_that_hangs_costs_the_time_limit_and_no_more(
    tmp_path: Path, audit: AuditDatabase
) -> None:
    async with _gateway(tmp_path) as gateway:
        # A lock that is not given back, as from a process that hangs.
        holder = asyncio.create_task(
            asyncio.to_thread(
                audit.server.sql,
                f"SELECT pg_advisory_lock({_CHAIN_LOCK}), pg_sleep(3)",
                database=audit.name,
            )
        )
        await asyncio.sleep(0.5)
        started = time.monotonic()
        assert await _call(gateway, "send") == "not_sent: audit_unavailable"
        assert time.monotonic() - started < 2
        await holder
        await _until(gateway, "ok")

    assert audit.broken_at() is None


async def test_the_outcome_goes_to_the_outbox_when_the_database_leaves_mid_call(
    tmp_path: Path, audit: AuditDatabase
) -> None:
    upstream = Upstream(delays=[0.8])
    async with _gateway(tmp_path, upstream) as gateway:
        sending = asyncio.create_task(_call(gateway, "send"))
        while not upstream.calls:
            await asyncio.sleep(0.01)
        with _no_database(audit):
            assert await sending == "ok"
            assert _waiting(tmp_path) == 1
        await _until(gateway, "ok")

    assert [row["outcome"] for row in audit.records()] == [None, "completed"]
    assert len(upstream.calls) == 1


async def test_an_outcome_saved_nowhere_stops_writes_until_it_is_saved(
    tmp_path: Path, audit: AuditDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    upstream = Upstream(delays=[0.8])
    async with _gateway(tmp_path, upstream) as gateway:
        sending = asyncio.create_task(_call(gateway, "send"))
        while not upstream.calls:
            await asyncio.sleep(0.01)
        with _no_outbox(tmp_path):
            with _no_database(audit):
                # The mail went out, so that is what the caller hears.
                assert await sending == "ok"
                assert await _state(gateway) == "failing"
                assert "audit_outcome_not_saved" in caplog.text

                assert await _call(gateway, "send") == "not_sent: audit_unavailable"
                # Not even a read: it could be recorded nowhere.
                assert await _call(gateway, "lookup") == "not_sent: audit_unavailable"
                assert len(upstream.calls) == 1
            # The database alone is enough to save it.
            for _ in range(100):
                if len(audit.records()) == 2:
                    break
                await asyncio.sleep(0.05)
        await _until(gateway, "ok")
        assert await _call(gateway, "send") == "ok"

    assert [(row["kind"], row["outcome"]) for row in audit.records()[:2]] == [
        ("received", None),
        ("finished", "completed"),
    ]
    assert audit.broken_at() is None


async def test_storage_errors_show_no_values(
    tmp_path: Path, audit: AuditDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    output = io.StringIO()
    monkeypatch.setattr("sys.stdout", output)
    configure_logging("DEBUG")
    try:
        async with _gateway(tmp_path) as gateway:
            with _no_database(audit), _no_outbox(tmp_path):
                await _call(gateway, "lookup")
            await _call(gateway, "send")
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)

    logs = output.getvalue()
    assert "audit_outbox_unavailable" in logs
    assert "hello" not in logs
    for secret in (audit.url(), audit.content_keys.split()[1], audit.chain_keys.split()[1]):
        assert secret not in logs
