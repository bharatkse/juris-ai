"""
A hosted call cut off by the turn's deadline, or cancelled from outside,
closes its HTTP connection and is logged (WARNING, in the call's span).

A real local socket stands in for the provider: it accepts the request and
never answers, then waits for the client to hang up. That the server sees
EOF is what proves the request was cancelled, not just abandoned while its
connection stays open.
"""

from __future__ import annotations

import asyncio
import logging

import pytest

from core.deadline import deadline_within
from core.exceptions.client import ClientTimeoutError
from tests.builders.adapters.clients.llm import build_llm_request
from tests.unit.fixtures.adapters.clients.hosted import hosted_client

pytestmark = pytest.mark.asyncio

_BASE_LOGGER = "adapters.clients.llm.base"


class _SilentProvider:
    """Accepts connections, reads the request, never answers; notes EOF."""

    def __init__(self) -> None:
        self.received = asyncio.Event()
        self.closed = asyncio.Event()
        self._server: asyncio.base_events.Server | None = None

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        self.received.set()
        try:
            while await reader.read(65536):
                pass
        except ConnectionError:
            pass
        self.closed.set()
        writer.close()

    async def __aenter__(self) -> str:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        port = self._server.sockets[0].getsockname()[1]
        return f"http://127.0.0.1:{port}"

    async def __aexit__(self, *exc: object) -> None:
        assert self._server is not None
        self._server.close()


@pytest.fixture
def cancel_logs(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.WARNING, logger=_BASE_LOGGER)
    return caplog


def _cancel_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if getattr(r, "operation", None) == "llm_call_cancelled"]


@pytest.mark.parametrize("provider", ["xai", "groq", "anthropic"])
async def test_the_turn_deadline_closes_the_http_request_and_logs_it(
    provider: str,
    cancel_logs: pytest.LogCaptureFixture,
) -> None:
    silent = _SilentProvider()
    async with silent as base_url:
        client = hosted_client(provider, base_url=base_url)

        with deadline_within(0.5), pytest.raises(ClientTimeoutError):
            await client.generate(request=build_llm_request())

        assert silent.received.is_set()
        await asyncio.wait_for(silent.closed.wait(), timeout=2)
        await client.aclose()

    (record,) = _cancel_records(cancel_logs)
    assert record.levelno == logging.WARNING
    assert record.cause == "deadline"
    assert record.provider == provider


async def test_an_outer_cancel_closes_the_http_request_and_logs_it(
    cancel_logs: pytest.LogCaptureFixture,
) -> None:
    """The execution session's timeout cancels the graph, not the call's own wait_for."""

    silent = _SilentProvider()
    async with silent as base_url:
        client = hosted_client("xai", base_url=base_url)
        with deadline_within(30):
            task = asyncio.create_task(client.generate(request=build_llm_request()))
            await asyncio.wait_for(silent.received.wait(), timeout=2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        await asyncio.wait_for(silent.closed.wait(), timeout=2)
        await client.aclose()

    (record,) = _cancel_records(cancel_logs)
    assert record.cause == "cancelled"
    assert record.model == "grok-4.7"


class _StreamingProvider(_SilentProvider):
    """Sends one chunk of a stream, then nothing more; notes EOF."""

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        event = b'data: {"choices":[{"delta":{"content":"He"},"finish_reason":null}]}\n\n'
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
            b"Transfer-Encoding: chunked\r\n\r\n" + f"{len(event):x}\r\n".encode() + event + b"\r\n"
        )
        await writer.drain()
        try:
            while await reader.read(65536):
                pass
        except ConnectionError:
            pass
        self.closed.set()
        writer.close()


@pytest.mark.parametrize("provider", ["groq", "xai"])
@pytest.mark.parametrize("how", ["cancelled", "closed by its reader"])
async def test_a_stream_stopped_midway_closes_the_http_request_and_logs_it(
    provider: str, how: str, cancel_logs: pytest.LogCaptureFixture
) -> None:
    server = _StreamingProvider()
    async with server as url:
        client = hosted_client(provider, base_url=url)
        stream = client.stream(request=build_llm_request())
        assert (await anext(stream)).content == "He"
        if how == "cancelled":
            waiting = asyncio.ensure_future(anext(stream))
            await asyncio.sleep(0.05)
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting
        else:
            await stream.aclose()  # type: ignore[attr-defined]
        await asyncio.wait_for(server.closed.wait(), timeout=2)
        await client.aclose()

    [record] = [
        r for r in cancel_logs.records if getattr(r, "operation", "") == "llm_call_cancelled"
    ]
    assert (record.provider, record.cause) == (provider, "cancelled")
