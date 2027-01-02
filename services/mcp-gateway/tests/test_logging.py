"""What the gateway logs, and what it never logs or passes on."""

from __future__ import annotations

import io
import json
import logging
from collections.abc import Iterator
from pathlib import Path

import pytest
from harness import Upstream, running_gateway

from mcp_gateway.main import configure_logging


@pytest.fixture
def log_output(monkeypatch: pytest.MonkeyPatch) -> Iterator[io.StringIO]:
    """The gateway's own logging setup, at DEBUG, into a buffer."""

    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    stream = io.StringIO()
    monkeypatch.setattr("sys.stdout", stream)
    configure_logging("DEBUG")
    yield stream
    root.handlers[:] = handlers
    root.setLevel(level)


async def test_token_reaches_neither_the_logs_nor_the_upstream(
    tmp_path: Path, log_output: io.StringIO
) -> None:
    upstream = Upstream(delays=[0, 5])
    async with running_gateway(tmp_path, upstream=upstream, UPSTREAM_CALL_TIMEOUT_S=0.3) as gateway:
        good, slow = gateway.signer.token(), gateway.signer.token()
        bad = gateway.signer.token(aud="other")
        for token in (good, slow, bad):
            await gateway.post(token=token)
        await gateway.post(token=good, headers={"X-Api-Key": "caller-secret"}, tool="lookup")

    logs = log_output.getvalue()
    sent = json.dumps(upstream.headers) + b"".join(upstream.bodies).decode()
    assert upstream.calls
    for token in (good, slow, bad):
        # The signature alone would be enough to spot a partial leak.
        for part in (token, token.split(".")[1], token.split(".")[2]):
            assert part not in logs
            assert part not in sent
    assert all("authorization" not in headers for headers in upstream.headers)
    assert "caller-secret" not in sent
    assert "user-1" not in sent


async def test_one_line_per_call_without_arguments(tmp_path: Path, log_output: io.StringIO) -> None:
    upstream = Upstream(delays=[0, 5])
    async with running_gateway(tmp_path, upstream=upstream, UPSTREAM_CALL_TIMEOUT_S=0.3) as gateway:
        token = gateway.signer.token()
        await gateway.post(token=token)
        await gateway.post(token=gateway.signer.token())
        await gateway.post(token=token, tool="made-up-by-the-caller")

    lines = [json.loads(line) for line in log_output.getvalue().splitlines()]
    calls = [line for line in lines if line["message"] == "mcp_tool_call"]
    assert [(call["tool"], call["verdict"], call["reason"]) for call in calls] == [
        ("send", "allowed", "ok"),
        ("send", "outcome_unknown", "outcome_unknown"),
        (None, "denied", "unknown_tool"),
    ]
    assert [call["outcome"] for call in calls] == [None, "unknown", "not_sent"]
    assert all(call["user_id"] == "user-1" and call["latency_ms"] >= 0 for call in calls)
    assert "hello" not in log_output.getvalue()
    assert "made-up-by-the-caller" not in log_output.getvalue()
