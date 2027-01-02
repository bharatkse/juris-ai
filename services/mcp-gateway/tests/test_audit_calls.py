"""What the audit holds after a call, however the call ended."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx2
import pytest
from harness import AuditDatabase, Gateway, Upstream, approval_of, running_gateway
from mcp import MCPError

SECRET = "ann@example.com"


async def _call(gateway: Gateway, tool: str, text: str = SECRET) -> str:
    """The reason the caller got, or "ok"."""

    async with gateway.client(approval=approval_of({"text": text})) as client:
        try:
            await client.call_tool(tool, {"text": text})
        except MCPError as exc:
            return str(exc.data["reason"])
    return "ok"


def _summary(audit: AuditDatabase) -> list[tuple[str, str | None, str | None, str | None]]:
    return [(row["kind"], row["tool"], row["outcome"], row["reason"]) for row in audit.records()]


async def _wait_for(audit: AuditDatabase, count: int) -> None:
    for _ in range(100):
        if len(audit.records()) >= count:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"{len(audit.records())} records, not {count}")


async def test_a_write_is_recorded_before_and_after(gateway: Gateway, audit: AuditDatabase) -> None:
    assert await _call(gateway, "send") == "ok"

    received, finished = audit.records()
    assert (received["kind"], finished["kind"]) == ("received", "finished")
    assert received["call_id"] == finished["call_id"]
    assert received["received_at"] == finished["received_at"] == received["occurred_at"]
    assert received["occurred_at"] < finished["occurred_at"]
    assert (finished["outcome"], finished["reason"], finished["rule"]) == (
        "completed",
        "ok",
        "legal-send",
    )
    for row in (received, finished):
        assert (row["user_id"], row["role"], row["agent"]) == ("user-1", "member", "legal")
        assert (row["server"], row["tool"]) == ("test-server", "send")
    assert audit.open(received) == {
        "server": "test-server",
        "tool": "send",
        "arguments": {"text": SECRET},
    }
    assert audit.open(finished)["result"]["content"][0]["text"] == f"send: {SECRET}"
    assert audit.broken_at() is None


async def test_what_a_read_returned_is_not_kept(gateway: Gateway, audit: AuditDatabase) -> None:
    assert await _call(gateway, "lookup") == "ok"

    received, finished = audit.records()
    assert audit.open(received)["arguments"] == {"text": SECRET}
    assert finished["outcome"] == "completed"
    assert finished["ciphertext"] is None


async def test_nothing_a_caller_sent_is_readable_in_the_database(
    gateway: Gateway, audit: AuditDatabase
) -> None:
    await _call(gateway, "send")
    await _call(gateway, "made-up-tool")
    await gateway.post(token=gateway.signer.token(), server="made-up-server")
    await _wait_for(audit, 5)

    stored = json.dumps(
        [
            audit.rows(f"SELECT * FROM {{s}}.{table}")
            for table in ("audit_records", "audit_record_keys", "audit_record_index")
        ]
    )
    for text in (SECRET, "made-up-tool", "made-up-server"):
        assert text not in stored
        # bytea comes back in hex.
        assert text.encode().hex() not in stored
    assert audit.open(audit.records()[2])["tool"] == "made-up-tool"


@pytest.mark.parametrize(
    ("upstream", "tool", "outcome", "reason", "calls"),
    [
        (Upstream(tool_error=True), "send", "unknown", "outcome_unknown", 1),
        (Upstream(tool_error=True), "lookup", "completed", "tool_error", 1),
        (Upstream(delays=[5]), "send", "unknown", "outcome_unknown", 1),
        (Upstream(delays=[5, 5]), "lookup", "failed", "upstream_timeout", 2),
        (Upstream(refuse_calls_with=-32601), "send", "failed", "upstream_rejected", 0),
        (Upstream(up=False), "send", "not_sent", "upstream_unavailable", 0),
        (Upstream(), "unlisted", "not_sent", "unknown_tool", 0),
    ],
    ids=["write-error", "read-error", "write-lost", "read-lost", "rejected", "down", "unlisted"],
)
async def test_every_outcome_is_recorded(
    tmp_path: Path,
    audit: AuditDatabase,
    upstream: Upstream,
    tool: str,
    outcome: str,
    reason: str,
    calls: int,
) -> None:
    async with running_gateway(tmp_path, upstream=upstream, UPSTREAM_CALL_TIMEOUT_S=0.3) as gateway:
        await _call(gateway, tool)

    known = None if tool == "unlisted" else tool
    assert _summary(audit) == [
        ("received", known, None, None),
        ("finished", known, outcome, reason),
    ]
    assert len(upstream.calls) == calls


async def test_the_answer_behind_an_unknown_outcome_is_kept(
    tmp_path: Path, audit: AuditDatabase
) -> None:
    """The caller only learns "unknown"; whoever looks into it needs the answer."""

    async with running_gateway(tmp_path, upstream=Upstream(tool_error=True)) as gateway:
        await _call(gateway, "send")

    assert audit.open(audit.records()[1])["result"]["isError"] is True


async def test_a_denied_call_is_recorded(gateway: Gateway, audit: AuditDatabase) -> None:
    async with gateway.client(role="reader") as client:
        with pytest.raises(MCPError):
            await client.call_tool("send", {"text": SECRET})

    _, finished = audit.records()
    assert finished["outcome"] == "not_sent"
    assert finished["reason"] not in ("ok", "internal_error")
    assert gateway.upstream.calls == []


async def test_refusals_before_a_call_are_recorded_without_arguments(
    gateway: Gateway, audit: AuditDatabase
) -> None:
    token = gateway.signer.token()
    await gateway.post(token=gateway.signer.token(policy_version="old"))
    await gateway.post(token=token, server="made-up")
    await gateway.post(token=token, headers={"MCP-Protocol-Version": "2025-06-18"})
    # The SDK's own refusal: the header names another tool than the body.
    await gateway.post(token=token, headers={"Mcp-Name": "lookup"})
    await _wait_for(audit, 4)

    rows = {row["reason"]: row for row in audit.records()}
    assert rows.keys() == {
        "policy_version_mismatch",
        "unknown_server",
        "protocol_version_unsupported",
        "protocol_error",
    }
    for reason, row in rows.items():
        assert (row["kind"], row["outcome"], row["user_id"]) == ("refused", "not_sent", "user-1")
        assert row["server"] == (None if reason == "unknown_server" else "test-server")
    assert audit.open(rows["unknown_server"]) == {"server": "made-up"}
    assert rows["protocol_error"]["ciphertext"] is None


async def test_nobody_without_a_valid_token_can_add_a_record(
    gateway: Gateway, audit: AuditDatabase
) -> None:
    assert (await gateway.post()).status_code == 401
    assert (await gateway.post(token=gateway.signer.token(aud="other"))).status_code == 401
    assert (await gateway.post(token=gateway.signer.token(), method="tools/list")).is_success

    assert audit.records() == []


async def test_the_outcome_is_recorded_when_the_caller_leaves(
    tmp_path: Path, audit: AuditDatabase
) -> None:
    upstream = Upstream(delays=[1])
    async with running_gateway(tmp_path, upstream=upstream) as gateway:
        sending = asyncio.create_task(gateway.post(token=gateway.signer.token()))
        while not upstream.calls:
            await asyncio.sleep(0.01)
        sending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await sending
        await _wait_for(audit, 2)

    assert _summary(audit)[1][2] in ("completed", "unknown")
    assert len(upstream.calls) == 1


async def test_arguments_that_are_too_large_are_refused(
    tmp_path: Path, audit: AuditDatabase
) -> None:
    async with running_gateway(tmp_path, AUDIT_MAX_CONTENT_KB=1) as gateway:
        assert await _call(gateway, "send", "x" * 2000) == "content_too_large"
        assert gateway.upstream.calls == []

    assert _summary(audit)[1][2:] == ("not_sent", "content_too_large")
    assert audit.open(audit.records()[0]) == {"too_large": True}


async def test_a_slow_server_does_not_hold_up_other_calls(
    tmp_path: Path, audit: AuditDatabase
) -> None:
    """The chain's lock is never held while a server is asked."""

    upstream = Upstream(delays=[1.5])
    async with running_gateway(tmp_path, upstream=upstream) as gateway:
        slow = asyncio.create_task(_call(gateway, "send"))
        while not upstream.calls:
            await asyncio.sleep(0.01)
        assert await asyncio.wait_for(_call(gateway, "send"), timeout=1) == "ok"
        assert not slow.done()
        assert await slow == "ok"

    assert [row["sequence"] for row in audit.records()] == [1, 2, 3, 4]
    assert audit.broken_at() is None


async def test_health_shows_the_state_of_the_audit(gateway: Gateway) -> None:
    async with httpx2.AsyncClient() as client:
        for _ in range(50):
            health = (await client.get(f"{gateway.origin}/health")).json()
            if health["audit"]["state"] == "ok":
                return
            await asyncio.sleep(0.05)
    raise AssertionError(health)
