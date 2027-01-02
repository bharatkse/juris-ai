"""
The send switches: what each one stops, that a change can't be missed, and
that every change is in the audit.
"""

from __future__ import annotations

import asyncio
import io
from pathlib import Path
from typing import Any

import httpx2
import pytest
from harness import AUDIENCE, AuditDatabase, Gateway, Upstream, approval_of, running_gateway
from test_approvals import HELLO, SENT, _processes, _send, _uses
from test_audit_reading import log_output  # noqa: F401 -- a fixture

from mcp_gateway.sends import store, switches
from mcp_gateway.sends.__main__ import main

SWITCHES = f"{AUDIENCE}-switches"
REASON = "Leaked key, incident 4711"
BLOCKED = ("not_sent", "sends_blocked")
SERVER = {"server": "test-server"}
TOOL = {**SERVER, "tool": "send"}

BEFORE_SWITCHES = "b13d959ab6ef"


async def _ask(
    gateway: Gateway, method: str = "GET", *, token: str | None = None, **request: Any
) -> httpx2.Response:
    token = token or gateway.signer.token(aud=SWITCHES, role="admin", agent=None, sub="admin-1")
    async with httpx2.AsyncClient(timeout=20) as client:
        return await client.request(
            method,
            f"{gateway.origin}/send-switches",
            headers={"Authorization": f"Bearer {token}"},
            **request,
        )


async def _switch(gateway: Gateway, blocked: bool, **scope: str) -> dict[str, Any]:
    response = await _ask(gateway, "POST", json={**scope, "blocked": blocked, "reason": REASON})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _off(state: dict[str, Any]) -> list[tuple[str | None, str | None]]:
    return [(item["server"], item["tool"]) for item in state["switches"] if item["blocked"]]


def _changes(audit: AuditDatabase) -> list[dict[str, Any]]:
    return [row for row in audit.records() if row["kind"] == "switch"]


# --- What a switch stops ------------------------------------------------------


@pytest.mark.parametrize("scope", [{}, SERVER, TOOL], ids=["all", "server", "tool"])
async def test_a_switch_stops_sends_and_keeps_their_approval(
    gateway: Gateway, audit: AuditDatabase, scope: dict[str, str]
) -> None:
    token = gateway.signer.token(approval=approval_of(HELLO))

    state = await _switch(gateway, True, **scope)
    assert _off(state) == [(scope.get("server"), scope.get("tool"))]
    assert await _send(gateway, token) == BLOCKED
    assert gateway.upstream.calls == []
    assert _uses(audit) == []
    async with gateway.client() as client:
        assert not (await client.call_tool("lookup", HELLO)).is_error
    gateway.upstream.calls.clear()

    assert _off(await _switch(gateway, False, **scope)) == []
    assert await _send(gateway, token) == ("completed", "ok")
    assert gateway.upstream.calls == SENT


async def test_one_switch_that_is_off_is_enough(gateway: Gateway) -> None:
    await _switch(gateway, True, **TOOL)
    await _switch(gateway, False)
    await _switch(gateway, False, **SERVER)
    assert await _send(gateway) == BLOCKED
    assert gateway.upstream.calls == []


async def test_nothing_is_sent_until_sends_are_switched_on_once(
    gateway: Gateway, audit: AuditDatabase
) -> None:
    """As after the migration, or if the row is lost."""

    audit.server.sql("DELETE FROM mcp_gateway.send_switches", database=audit.name)
    state = (await _ask(gateway)).json()
    assert _off(state) == [(None, None)]
    assert state["switches"][0]["changed_at"] is None
    await _switch(gateway, False, **TOOL)
    assert await _send(gateway) == BLOCKED
    await _switch(gateway, False)
    assert await _send(gateway) == ("completed", "ok")


@pytest.mark.parametrize("stored", [True, False], ids=["stored_off", "stored_on"])
async def test_the_setting_overrides_the_stored_switches(
    tmp_path: Path, audit: AuditDatabase, stored: bool
) -> None:
    async with running_gateway(tmp_path, BLOCK_WRITES=True) as gateway:
        state = await _switch(gateway, stored)
        assert state["blocked_by_setting"] is True
        assert (await _ask(gateway)).json()["blocked_by_setting"] is True
        async with httpx2.AsyncClient() as client:
            health = (await client.get(f"{gateway.origin}/health")).json()
        assert health["writes_blocked"] is True

        assert await _send(gateway) == BLOCKED
        assert gateway.upstream.calls == []
        async with gateway.client() as client:
            assert not (await client.call_tool("lookup", HELLO)).is_error
    assert _uses(audit) == []


# --- While sends run ----------------------------------------------------------


async def test_a_send_under_way_ends_and_is_counted(tmp_path: Path) -> None:
    upstream = Upstream(delays=[1.0])
    async with running_gateway(tmp_path, upstream=upstream) as gateway:
        sending = asyncio.create_task(_send(gateway))
        async with asyncio.timeout(10):
            while not upstream.calls:
                await asyncio.sleep(0.01)

        assert (await _switch(gateway, True))["running"] == 1
        assert await _send(gateway) == BLOCKED
        assert await sending == ("completed", "ok")
        assert (await _ask(gateway)).json()["running"] == 0
    assert upstream.calls == SENT


async def test_a_change_waits_for_a_send_that_has_passed_the_switches(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Or its answer would not count that send, which goes out afterwards."""

    read, go_on = asyncio.Event(), asyncio.Event()
    blocked = store._blocked

    async def reading(*args: Any, **kwargs: Any) -> bool:
        result = await blocked(*args, **kwargs)
        read.set()
        await go_on.wait()
        return result

    monkeypatch.setattr(store, "_blocked", reading)
    gateway.upstream.delays = [1.0]
    sending = asyncio.create_task(_send(gateway))
    await asyncio.wait_for(read.wait(), 10)
    changing = asyncio.create_task(_switch(gateway, True))
    assert not (await asyncio.wait({changing}, timeout=0.5))[0], "it did not wait"

    go_on.set()
    assert (await changing)["running"] == 1
    assert await sending == ("completed", "ok")


async def test_a_send_waits_for_a_change_that_is_being_saved(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Or it would go by the old switch."""

    changed, go_on = asyncio.Event(), asyncio.Event()
    append = switches.append

    async def saving(*args: Any, **kwargs: Any) -> Any:
        changed.set()
        await go_on.wait()
        return await append(*args, **kwargs)

    monkeypatch.setattr(switches, "append", saving)
    changing = asyncio.create_task(_switch(gateway, True))
    await asyncio.wait_for(changed.wait(), 10)
    sending = asyncio.create_task(_send(gateway))
    assert not (await asyncio.wait({sending}, timeout=0.5))[0], "it did not wait"

    go_on.set()
    await changing
    assert await sending == BLOCKED
    assert gateway.upstream.calls == []


async def test_no_send_starts_after_the_answer_in_any_process(
    tmp_path: Path, audit: AuditDatabase
) -> None:
    upstream = Upstream()
    async with _processes(tmp_path, upstream) as processes:
        started = await asyncio.gather(processes.start(), processes.start())
        gateways = [gateway for _, gateway in started]
        for _ in range(5):
            before = len(_uses(audit))
            sends = [
                asyncio.create_task(_send(gateway, approval=approval_of(HELLO)))
                for gateway in gateways * 8
            ]
            await asyncio.sleep(0.02)
            await _switch(gateways[1], True)
            claimed = len(_uses(audit))
            answers = await asyncio.gather(*sends)
            assert len(_uses(audit)) == claimed
            assert answers.count(("completed", "ok")) == claimed - before
            assert answers.count(BLOCKED) == len(sends) - (claimed - before)
            await _switch(gateways[0], False)
    assert len(upstream.calls) == len(_uses(audit))


# --- The database -------------------------------------------------------------


async def test_nothing_is_sent_when_the_switches_cannot_be_read(
    gateway: Gateway, audit: AuditDatabase
) -> None:
    audit.server.sql("ALTER TABLE mcp_gateway.send_switches RENAME TO away", database=audit.name)
    assert await _send(gateway) == ("not_sent", "approval_unavailable")
    assert gateway.upstream.calls == []
    response = await _ask(gateway)
    assert (response.status_code, response.json()) == (503, {"error": "switches_unavailable"})


async def test_a_change_that_cannot_be_recorded_is_not_made(
    gateway: Gateway, audit: AuditDatabase
) -> None:
    audit.server.sql("ALTER TABLE mcp_gateway.audit_records RENAME TO away", database=audit.name)
    response = await _ask(gateway, "POST", json={"blocked": True, "reason": REASON})
    assert response.status_code == 503
    audit.server.sql("ALTER TABLE mcp_gateway.away RENAME TO audit_records", database=audit.name)
    assert _off((await _ask(gateway)).json()) == []
    assert _changes(audit) == []


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE mcp_gateway.send_switches SET blocked = false",
        "DELETE FROM mcp_gateway.send_switches",
        "INSERT INTO mcp_gateway.send_switches VALUES ('a', '', false, now(), 'x')",
    ],
    ids=["change", "remove", "add"],
)
def test_the_call_path_cannot_change_a_switch(audit: AuditDatabase, statement: str) -> None:
    with pytest.raises(RuntimeError, match="permission denied"):
        audit.server.sql(f"SET ROLE mcp_gateway_writer; {statement}", database=audit.name)


async def test_a_downgrade_does_not_lift_a_block(gateway: Gateway, audit: AuditDatabase) -> None:
    await _switch(gateway, True)
    with pytest.raises(RuntimeError, match="1 send switch"):
        audit.server.alembic(audit.name, "downgrade", BEFORE_SWITCHES)
    await _switch(gateway, False)
    audit.server.alembic(audit.name, "downgrade", BEFORE_SWITCHES)
    audit.server.alembic(audit.name, "upgrade", "head")
    assert _off((await _ask(gateway)).json()) == [(None, None)]


# --- Who, and the audit -------------------------------------------------------


@pytest.mark.parametrize(
    ("claims", "status"),
    [
        ({"role": "member"}, 403),
        ({"role": "reader"}, 403),
        ({"role": "no-such-role"}, 403),
        ({"aud": AUDIENCE, "agent": "legal"}, 401),
        ({"aud": f"{AUDIENCE}-audit"}, 401),
        ({"policy_version": "another"}, 409),
    ],
)
async def test_only_an_administrator_with_a_token_for_it(
    gateway: Gateway, audit: AuditDatabase, claims: dict[str, str], status: int
) -> None:
    signed: dict[str, Any] = {"aud": SWITCHES, "role": "admin", "agent": None, **claims}
    token = gateway.signer.token(**signed)
    body = {"blocked": True, "reason": REASON}
    assert (await _ask(gateway, token=token)).status_code == status
    assert (await _ask(gateway, "POST", token=token, json=body)).status_code == status
    assert _changes(audit) == []
    assert await _send(gateway) == ("completed", "ok")


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"blocked": True}, 422),
        ({"blocked": True, "reason": "   short   "}, 422),
        ({"blocked": "yes", "reason": REASON}, 422),
        ({"reason": REASON}, 422),
        ({"blocked": True, "reason": REASON, "tool": "send"}, 422),
        ({"blocked": True, "reason": REASON, "sever": "test-server"}, 422),
        ({"blocked": True, "reason": REASON, "server": "another"}, 404),
        ({"blocked": True, "reason": REASON, **SERVER, "tool": "lookup"}, 404),
    ],
)
async def test_a_change_that_is_not_clear_is_refused(
    gateway: Gateway, audit: AuditDatabase, body: dict[str, Any], status: int
) -> None:
    assert (await _ask(gateway, "POST", json=body)).status_code == status
    assert _changes(audit) == []


async def test_a_change_is_recorded_with_its_reason_encrypted(
    gateway: Gateway,
    audit: AuditDatabase,
    log_output: io.StringIO,  # noqa: F811
) -> None:
    await _switch(gateway, True, **TOOL)
    state = await _switch(gateway, False, **TOOL)

    off, on = _changes(audit)
    assert [(row["outcome"], row["server"], row["tool"]) for row in (off, on)] == [
        ("blocked", "test-server", "send"),
        ("allowed", "test-server", "send"),
    ]
    assert (off["user_id"], off["role"]) == ("admin-1", "admin")
    assert off["token_id"]
    assert audit.open(off) == {"reason": REASON}
    assert audit.broken_at() is None
    (switch,) = (item for item in state["switches"] if item["tool"] == "send")
    assert switch["changed_by"] == "admin-1"
    assert "send_switch_changed" in log_output.getvalue()
    assert REASON not in log_output.getvalue()


# --- Without the API ----------------------------------------------------------


@pytest.fixture
def command(tmp_path: Path, audit: AuditDatabase, monkeypatch: pytest.MonkeyPatch) -> AuditDatabase:
    """The environment that a gateway container gives the command."""

    from harness import write_registry

    values = {
        "ENVIRONMENT": "testing",
        "JWKS_URL": "http://unused/jwks.json",
        "REGISTRY_PATH": write_registry(tmp_path / "r.yaml", Upstream(), "http://unused/mcp"),
        **audit.settings(tmp_path),
    }
    for name, value in values.items():
        monkeypatch.setenv(f"MCP_GATEWAY_{name}", str(value))
    return audit


def test_the_command_switches_and_is_recorded_the_same(
    command: AuditDatabase, capsys: pytest.CaptureFixture[str]
) -> None:
    change = ["--reason", REASON, "--by", "ops"]
    assert main(["block", *change]) == 0
    assert "BLOCKED  all sends" in capsys.readouterr().out
    assert main(["block", *change, "--server", "test-server", "--tool", "send"]) == 0
    assert main(["allow", *change]) == 0
    capsys.readouterr()
    assert main(["status"]) == 0
    shown = capsys.readouterr().out
    assert "allowed  all sends" in shown
    assert "BLOCKED  test-server / send" in shown

    changes = _changes(command)
    assert [(row["outcome"], row["tool"]) for row in changes] == [
        ("blocked", None),
        ("blocked", "send"),
        ("allowed", None),
    ]
    assert {row["user_id"] for row in changes} == {"command:ops"}
    assert command.open(changes[0]) == {"reason": REASON}
    assert command.broken_at() is None


@pytest.mark.parametrize(
    "arguments",
    [
        ["block", "--by", "ops"],
        ["block", "--by", "ops", "--reason", "short"],
        ["block", "--by", "", "--reason", REASON],
        ["block", "--by", "ops", "--reason", REASON, "--tool", "send"],
    ],
    ids=["no_reason", "short_reason", "nobody", "tool_without_server"],
)
def test_the_command_needs_a_reason_and_a_name(
    command: AuditDatabase, arguments: list[str]
) -> None:
    with pytest.raises(SystemExit):
        main(arguments)
    assert _changes(command) == []


def test_the_command_says_when_nothing_was_changed(
    command: AuditDatabase, capsys: pytest.CaptureFixture[str]
) -> None:
    change = ["--reason", REASON, "--by", "ops"]
    assert main(["block", *change, "--server", "another"]) == 1
    assert "nothing was changed" in capsys.readouterr().err
    command.server.sql(
        "ALTER TABLE mcp_gateway.audit_records RENAME TO away", database=command.name
    )
    assert main(["block", *change]) == 1
    shown = capsys.readouterr().err
    assert "MCP_GATEWAY_BLOCK_WRITES=true" in shown
    assert command.name not in shown
