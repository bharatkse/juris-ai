"""
with_keepalive() (api/utilities/streaming.py): the /chat/stream keep-alive
(JA-125). Items pass through in order, "keep-alive" fills each quiet
interval, the source's error is raised to the reader, and however the
reader stops, no task is left running and the source is closed.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextvars import ContextVar

import pytest

from api.utilities.streaming import KEEPALIVE_COMMENT, with_keepalive

INTERVAL = 0.05


def _other_tasks() -> set[asyncio.Task]:
    return {task for task in asyncio.all_tasks() if task is not asyncio.current_task()}


async def _collect(source: AsyncIterator[str], interval: float = INTERVAL) -> list[str]:
    return [item async for item in with_keepalive(source, interval_s=interval)]


def test_the_keep_alive_is_an_sse_comment() -> None:
    assert KEEPALIVE_COMMENT == ": keep-alive\n\n"


@pytest.mark.asyncio
async def test_items_pass_through_in_order_without_keep_alives_when_fast() -> None:
    async def source() -> AsyncIterator[str]:
        for item in ("a", "b", "c"):
            yield item

    assert await _collect(source(), interval=5) == ["a", "b", "c"]


@pytest.mark.asyncio
async def test_a_quiet_source_gets_a_keep_alive_each_interval() -> None:
    async def source() -> AsyncIterator[str]:
        yield "first"
        await asyncio.sleep(INTERVAL * 3.5)
        yield "last"

    items = await _collect(source())

    assert items[0] == "first"
    assert items[-1] == "last"
    assert items[1:-1] == ["keep-alive"] * 3


@pytest.mark.asyncio
async def test_the_source_error_is_raised_to_the_reader() -> None:
    received: list[str] = []

    async def source() -> AsyncIterator[str]:
        yield "a"
        raise ValueError("turn failed")

    with pytest.raises(ValueError, match="turn failed"):
        async for item in with_keepalive(source(), interval_s=INTERVAL):
            received.append(item)

    assert received == ["a"]
    assert not _other_tasks()


@pytest.mark.asyncio
async def test_a_cancelled_error_raised_by_the_source_reaches_the_reader() -> None:
    async def source() -> AsyncIterator[str]:
        raise asyncio.CancelledError
        yield  # pragma: no cover

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(_collect(source()), timeout=2)


@pytest.mark.asyncio
async def test_context_variables_set_by_the_source_hold_across_items() -> None:
    marker: ContextVar[str | None] = ContextVar("marker", default=None)

    async def source() -> AsyncIterator[str]:
        token = marker.set("turn")
        try:
            yield str(marker.get())
            await asyncio.sleep(INTERVAL * 1.5)
            yield str(marker.get())
        finally:
            marker.reset(token)  # raises if run in another context

    items = await _collect(source())

    assert [item for item in items if item != "keep-alive"] == ["turn", "turn"]


@pytest.mark.asyncio
async def test_a_reader_that_stops_early_leaves_no_task_and_closes_the_source() -> None:
    closed = asyncio.Event()

    async def source() -> AsyncIterator[str]:
        try:
            yield "a"
            await asyncio.sleep(30)
            yield "never"
        finally:
            closed.set()

    stream = with_keepalive(source(), interval_s=INTERVAL)
    assert await anext(stream) == "a"
    assert await anext(stream) == "keep-alive"
    await stream.aclose()

    assert closed.is_set()
    assert not _other_tasks()


@pytest.mark.asyncio
async def test_a_disconnect_cancels_the_turn_and_leaves_no_task() -> None:
    """The client going away: the response task reading the stream is
    cancelled, as Starlette does on disconnect."""

    started, cancelled = asyncio.Event(), asyncio.Event()

    async def source() -> AsyncIterator[str]:
        yield "progress"
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        yield "never"  # pragma: no cover

    reader = asyncio.create_task(_collect(source()))
    await asyncio.wait_for(started.wait(), timeout=2)
    await asyncio.sleep(INTERVAL * 2)  # a keep-alive or two in flight
    reader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await reader

    assert cancelled.is_set()
    assert not _other_tasks()


@pytest.mark.asyncio
async def test_a_cancel_in_the_same_tick_as_an_item_is_not_lost() -> None:
    """
    Python 3.11's wait_for returned an item that arrived with a cancel and
    dropped the cancel; the reader then sat at its next yield while the
    source ran on. The reader must end cancelled and the source with it.
    """

    source_cancelled = asyncio.Event()
    item_ready = asyncio.Event()

    async def source() -> AsyncIterator[str]:
        yield "first"
        item_ready.set()
        yield "second"  # queued in the same tick as the cancel below
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            source_cancelled.set()
            raise
        yield "never"

    async def read() -> None:
        async for _ in with_keepalive(source(), interval_s=5):
            pass

    reader = asyncio.create_task(read())
    await item_ready.wait()
    reader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await reader

    await asyncio.wait_for(source_cancelled.wait(), timeout=1)
    assert not _other_tasks()


@pytest.mark.asyncio
async def test_the_response_closes_its_body_when_the_client_is_gone() -> None:
    """
    Starlette stops iterating a body whose send failed but doesn't close
    it; ClosingStreamingResponse does, so the turn's task ends at once.
    """

    from api.utilities.streaming import ClosingStreamingResponse

    closed = asyncio.Event()

    async def body() -> AsyncIterator[str]:
        try:
            yield "one"
            yield "two"
        finally:
            closed.set()

    async def receive() -> dict:
        await asyncio.sleep(30)
        return {"type": "http.disconnect"}

    sent: list[dict] = []

    async def send(message: dict) -> None:
        sent.append(message)
        if message["type"] == "http.response.body":
            raise OSError("client went away")

    scope = {"type": "http", "asgi": {"spec_version": "2.4"}}
    with pytest.raises(Exception):  # noqa: B017 - Starlette's ClientDisconnect
        await ClosingStreamingResponse(body(), media_type="text/event-stream")(scope, receive, send)

    assert closed.is_set()
