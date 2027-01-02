"""
A write needs its user's approval for exactly that call, and an approval sends
once: whatever is repeated, raced, cut short or restarted.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

import httpx2
import pytest
from harness import (
    AuditDatabase,
    Gateway,
    JwksServer,
    Signer,
    Upstream,
    approval_of,
    audit_settings,
    running_gateway,
    serve,
    write_registry,
)
from juris_crypto import arguments_hash
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import create_async_engine

from mcp_gateway.errors import UpstreamUnavailableError
from mcp_gateway.sends.store import KEPT_FOR, delete_old_uses
from mcp_gateway.upstream.client import UpstreamClient

HELLO = {"text": "hello"}
SENT = [("send", HELLO)]
USED = ("unknown", "approval_used")
BEFORE_APPROVALS = "c0c6a91e61e2"


async def _send(gateway: Gateway, token: str | None = None, **claims: Any) -> tuple[str, str]:
    """The outcome and reason the caller gets."""

    response = await gateway.post(token=token or gateway.signer.token(**claims))
    if response.status_code == 401:
        return response.headers["mcp-gateway-outcome"], response.headers["mcp-gateway-refused"]
    body = response.json()
    if "result" in body:
        return "completed", "ok"
    return body["error"]["data"]["outcome"], body["error"]["data"]["reason"]


def _uses(audit: AuditDatabase) -> list[dict[str, Any]]:
    return audit.rows("SELECT * FROM {s}.approval_uses ORDER BY claimed_at")


def _states(audit: AuditDatabase) -> list[str]:
    return [row["state"] for row in _uses(audit)]


# --- What the approval is for -------------------------------------------------


async def test_an_approved_write_is_sent(gateway: Gateway, audit: AuditDatabase) -> None:
    assert await _send(gateway) == ("completed", "ok")
    assert gateway.upstream.calls == SENT
    assert _states(audit) == ["used"]


@pytest.mark.parametrize(
    ("approval", "reason"),
    [
        (None, "approval_missing"),
        (approval_of(HELLO, server="other-server"), "approval_mismatch"),
        (approval_of(HELLO, tool="lookup"), "approval_mismatch"),
        (approval_of({"text": "Hello"}), "approval_mismatch"),
        (approval_of({"text": "hello", "cc": "x"}), "approval_mismatch"),
        (approval_of({}), "approval_mismatch"),
    ],
    ids=["none", "server", "tool", "argument", "more_arguments", "no_arguments"],
)
async def test_a_write_without_its_own_approval_is_not_sent(
    gateway: Gateway, audit: AuditDatabase, approval: dict[str, str] | None, reason: str
) -> None:
    assert await _send(gateway, approval=approval) == ("not_sent", reason)
    assert gateway.upstream.calls == []
    # It isn't used up by that.
    assert _uses(audit) == []
    assert audit.records()[-1]["reason"] == reason


@pytest.mark.parametrize(
    "approval",
    [
        "appr_1",
        {},
        {"id": "appr_1"},
        {**approval_of(HELLO), "id": ""},
        {**approval_of(HELLO), "id": "a" * 81},
        {**approval_of(HELLO), "tool": None},
        {**approval_of(HELLO), "tool": ["send"]},
        {**approval_of(HELLO), "any": "thing"},
    ],
    ids=["text", "empty", "id_only", "empty_id", "long_id", "no_tool", "tool_list", "extra"],
)
async def test_a_malformed_approval_makes_the_token_invalid(
    gateway: Gateway, approval: Any
) -> None:
    assert await _send(gateway, approval=approval) == ("not_sent", "unauthenticated")
    assert gateway.upstream.calls == []


async def test_an_expired_approval_token_is_not_sent(gateway: Gateway) -> None:
    now = int(time.time())
    token = gateway.signer.token(iat=now - 120, exp=now - 60)
    assert await _send(gateway, token) == ("not_sent", "unauthenticated")
    assert gateway.upstream.calls == []


async def test_nobody_else_can_make_or_change_an_approval(gateway: Gateway) -> None:
    forged = Signer(kid=gateway.signer.kid)
    assert await _send(gateway, forged.token()) == ("not_sent", "unauthenticated")

    # Another user put into a real token.
    header, payload, signature = gateway.signer.token().split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=="))
    claims["sub"] = "user-2"
    changed = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    assert await _send(gateway, f"{header}.{changed}.{signature}") == (
        "not_sent",
        "unauthenticated",
    )
    assert gateway.upstream.calls == []


async def test_a_read_needs_no_approval_and_uses_none(
    gateway: Gateway, audit: AuditDatabase
) -> None:
    for approval in (None, approval_of(HELLO)):
        async with gateway.client(approval=approval) as client:
            assert not (await client.call_tool("lookup", HELLO)).is_error
    assert _uses(audit) == []


# --- Once ---------------------------------------------------------------------


async def test_a_repeated_token_does_not_send_again(gateway: Gateway) -> None:
    token = gateway.signer.token()
    assert await _send(gateway, token) == ("completed", "ok")
    assert await _send(gateway, token) == USED
    assert gateway.upstream.calls == SENT


async def test_a_new_token_for_a_used_approval_does_not_send_again(gateway: Gateway) -> None:
    approval = approval_of(HELLO)
    assert await _send(gateway, approval=approval) == ("completed", "ok")
    assert await _send(gateway, approval=approval) == USED
    assert gateway.upstream.calls == SENT


@pytest.mark.parametrize(
    ("upstream", "first"),
    [
        (Upstream(tool_error=True), ("unknown", "outcome_unknown")),
        (Upstream(delays=[1]), ("unknown", "outcome_unknown")),
        # Not a "not sent": the server saw it.
        (Upstream(refuse_calls_with=-32601), ("failed", "upstream_rejected")),
    ],
    ids=["error", "timeout", "rejected"],
)
async def test_anything_but_not_sent_uses_the_approval_for_good(
    tmp_path: Path, audit: AuditDatabase, upstream: Upstream, first: tuple[str, str]
) -> None:
    approval = approval_of(HELLO)
    async with running_gateway(tmp_path, upstream=upstream, UPSTREAM_CALL_TIMEOUT_S=0.3) as gateway:
        assert await _send(gateway, approval=approval) == first
        upstream.tool_error, upstream.refuse_calls_with = False, None
        assert await _send(gateway, approval=approval) == USED
    assert len([body for body in upstream.bodies if b'"tools/call"' in body]) == 1
    assert _states(audit) == ["used"]


async def test_only_a_proven_not_sent_releases_the_approval_and_only_for_a_new_token(
    gateway: Gateway, audit: AuditDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def unreachable(*_: Any, **__: Any) -> Any:
        raise UpstreamUnavailableError

    approval = approval_of(HELLO)
    # Both issued before the retry; the second is delivered after it.
    first, late = (gateway.signer.token(approval=approval) for _ in range(2))

    with monkeypatch.context() as patch:
        patch.setattr(UpstreamClient, "call_tool", unreachable)
        assert await _send(gateway, first) == ("not_sent", "upstream_unavailable")
    assert _states(audit) == ["released"]
    assert await _send(gateway, first) == USED
    assert gateway.upstream.calls == []

    assert await _send(gateway, approval=approval) == ("completed", "ok")
    for old in (first, late):
        assert await _send(gateway, old) == USED
    assert gateway.upstream.calls == SENT
    assert _states(audit) == ["released", "used"]


async def test_a_refusal_before_the_claim_does_not_use_the_approval(
    tmp_path: Path, audit: AuditDatabase
) -> None:
    upstream = Upstream()
    original = upstream.tools["send"]
    approval = approval_of(HELLO)
    async with running_gateway(tmp_path, upstream=upstream, TOOL_CACHE_TTL_S=0.001) as gateway:
        upstream.tools["send"] = original.model_copy(update={"description": "new"})
        assert await _send(gateway, approval=approval) == ("not_sent", "tool_quarantined")
        assert _uses(audit) == []
        upstream.tools["send"] = original
        assert await _send(gateway, approval=approval) == ("completed", "ok")


# --- The database -------------------------------------------------------------


async def test_no_send_when_the_claim_cannot_be_saved(
    gateway: Gateway, audit: AuditDatabase
) -> None:
    approval = approval_of(HELLO)
    audit.server.sql("ALTER TABLE mcp_gateway.approval_uses RENAME TO away", database=audit.name)
    assert await _send(gateway, approval=approval) == ("not_sent", "approval_unavailable")
    assert gateway.upstream.calls == []

    audit.server.sql("ALTER TABLE mcp_gateway.away RENAME TO approval_uses", database=audit.name)
    assert await _send(gateway, approval=approval) == ("completed", "ok")


async def test_a_use_holds_no_arguments_and_no_hash_of_them(
    gateway: Gateway, audit: AuditDatabase
) -> None:
    await _send(gateway)
    (row,) = _uses(audit)
    assert row.keys() == {
        "token_id",
        "approval_id",
        "call_id",
        "state",
        "claimed_at",
        "confirmed_at",
        "finished_at",
    }
    assert row["call_id"] == audit.records()[0]["call_id"]
    assert arguments_hash(HELLO) not in json.dumps(row)


async def test_uses_are_deleted_once_no_retry_is_possible(
    gateway: Gateway, audit: AuditDatabase
) -> None:
    # Longer than HITL_SEND_WINDOW_HOURS can be: 7 days.
    assert KEPT_FOR.days == 8
    for age in ("7 days 23 hours", "8 days 1 hour"):
        await _send(gateway)
        audit.server.sql(
            "UPDATE mcp_gateway.approval_uses SET claimed_at = claimed_at"
            f" - interval '{age}' WHERE claimed_at > now() - interval '1 hour'",
            database=audit.name,
        )
    engine = create_async_engine(audit.url("mcp_gateway_operator"))
    assert await delete_old_uses(engine) == 1
    await engine.dispose()
    assert len(_uses(audit)) == 1


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM mcp_gateway.approval_uses",
        "UPDATE mcp_gateway.approval_uses SET approval_id = 'x'",
        "SELECT call_id FROM mcp_gateway.approval_uses",
    ],
    ids=["delete", "change", "read"],
)
async def test_the_call_path_cannot_forget_a_use(audit: AuditDatabase, statement: str) -> None:
    engine = create_async_engine(audit.url())
    async with engine.connect() as connection:
        with pytest.raises(ProgrammingError, match="permission denied"):
            await connection.execute(text(statement))
    await engine.dispose()


async def test_a_downgrade_does_not_forget_recent_uses(
    gateway: Gateway, audit: AuditDatabase
) -> None:
    await _send(gateway)
    with pytest.raises(RuntimeError, match="used in the last 24 hours"):
        audit.server.alembic(audit.name, "downgrade", BEFORE_APPROVALS)
    assert _states(audit) == ["used"]

    audit.server.sql(
        "UPDATE mcp_gateway.approval_uses SET claimed_at = claimed_at - interval '25 hours'",
        database=audit.name,
    )
    # The audit's records stay.
    audit.server.alembic(audit.name, "downgrade", BEFORE_APPROVALS)
    assert len(audit.records()) == 2
    audit.server.alembic(audit.name, "upgrade", "head")
    assert _uses(audit) == []


# --- Real processes -----------------------------------------------------------


class Processes:
    """Gateway processes that share a database and a server."""

    def __init__(self, env: dict[str, str], shared: Gateway, tmp_path: Path) -> None:
        self._env = env
        self._shared = shared
        self._tmp_path = tmp_path
        self.running: list[subprocess.Popen[bytes]] = []

    async def start(self) -> tuple[subprocess.Popen[bytes], Gateway]:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        with (self._tmp_path / f"gateway-{port}.log").open("wb") as log:
            process = subprocess.Popen(
                [sys.executable, Path(__file__).parent / "gateway_process.py", str(port)],
                env=self._env,
                stdout=log,
                stderr=log,
            )
        self.running.append(process)
        origin = f"http://127.0.0.1:{port}"
        async with asyncio.timeout(20), httpx2.AsyncClient() as client:
            while True:
                assert process.poll() is None, "the gateway did not start"
                with suppress(httpx2.HTTPError):
                    if (await client.get(f"{origin}/health")).is_success:
                        break
                await asyncio.sleep(0.05)
        shared = self._shared
        return process, Gateway(origin, shared.signer, shared.jwks, shared.upstream)


@asynccontextmanager
async def _processes(tmp_path: Path, upstream: Upstream) -> AsyncIterator[Processes]:
    signer = Signer()
    jwks = JwksServer(signers=[signer])
    async with serve(jwks.app()) as jwks_origin, serve(upstream.app()) as origin:
        settings = {
            "ENVIRONMENT": "testing",
            "JWKS_URL": f"{jwks_origin}/jwks.json",
            "REGISTRY_PATH": write_registry(tmp_path / "servers.yaml", upstream, f"{origin}/mcp"),
            "EGRESS_ALLOWLIST": origin,
            **audit_settings(tmp_path),
        }
        processes = Processes(
            {
                "PATH": os.environ["PATH"],
                "PYTHONPATH": os.pathsep.join(path for path in sys.path if path),
                **{f"MCP_GATEWAY_{name}": str(value) for name, value in settings.items()},
            },
            Gateway("", signer, jwks, upstream),
            tmp_path,
        )
        try:
            yield processes
        finally:
            for process in processes.running:
                process.kill()
                process.wait(timeout=10)


async def test_two_gateway_processes_racing_for_one_approval_send_once(
    tmp_path: Path, audit: AuditDatabase
) -> None:
    upstream = Upstream()
    rounds = 10
    async with _processes(tmp_path, upstream) as processes:
        started = await asyncio.gather(processes.start(), processes.start())
        gateways = [gateway for _, gateway in started]
        for _ in range(rounds):
            approval = approval_of(HELLO)
            same = gateways[0].signer.token(approval=approval)
            answers = await asyncio.gather(
                *(_send(gateway, same) for gateway in gateways),
                *(_send(gateway, approval=approval) for gateway in gateways * 2),
            )
            assert sorted(answers) == [("completed", "ok"), *[USED] * (len(answers) - 1)]
    assert upstream.calls == SENT * rounds
    assert _states(audit) == ["used"] * rounds


async def test_a_gateway_killed_during_the_send_never_sends_again(
    tmp_path: Path, audit: AuditDatabase
) -> None:
    upstream = Upstream(delays=[30])
    async with _processes(tmp_path, upstream) as processes:
        process, gateway = await processes.start()
        approval = approval_of(HELLO)
        token = gateway.signer.token(approval=approval)
        sending = asyncio.create_task(_send(gateway, token))
        async with asyncio.timeout(10):
            while not upstream.calls:
                await asyncio.sleep(0.01)
        process.kill()
        process.wait(timeout=10)
        with pytest.raises(httpx2.HTTPError):
            await sending
        assert _states(audit) == ["open"]

        _, gateway = await processes.start()
        assert await _send(gateway, token) == USED
        assert await _send(gateway, approval=approval) == USED
    assert upstream.calls == SENT


async def test_a_caller_that_leaves_does_not_free_the_approval(
    tmp_path: Path, audit: AuditDatabase
) -> None:
    upstream = Upstream(delays=[0.5])
    approval = approval_of(HELLO)
    async with running_gateway(tmp_path, upstream=upstream) as gateway:
        sending = asyncio.create_task(_send(gateway, approval=approval))
        async with asyncio.timeout(10):
            while not upstream.calls:
                await asyncio.sleep(0.01)
        sending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await sending
        assert await _send(gateway, approval=approval) == USED
    assert upstream.calls == SENT
