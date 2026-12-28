"""
Streaming utilities.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import suppress
from typing import Literal, TypeVar

import anyio
from pydantic import BaseModel
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

T = TypeVar("T")

# An SSE comment: EventSource and the web client ignore it; proxies see bytes.
KEEPALIVE_COMMENT = ": keep-alive\n\n"


def encode_sse_event(
    event: BaseModel,
    *,
    event_name: str | None = None,
    event_id: str | None = None,
    retry: int | None = None,
) -> str:
    """
    Encode a Server-Sent Event.
    """

    lines: list[str] = []

    if event_name is not None:
        lines.append(
            f"event: {event_name}",
        )

    if event_id is not None:
        lines.append(
            f"id: {event_id}",
        )

    if retry is not None:
        lines.append(
            f"retry: {retry}",
        )

    payload = json.dumps(
        event.model_dump(
            mode="json",
        ),
        separators=(",", ":"),
    )

    lines.append(
        f"data: {payload}",
    )

    return (
        "\n".join(
            lines,
        )
        + "\n\n"
    )


async def with_keepalive(
    source: AsyncIterator[T],
    *,
    interval_s: float,
) -> AsyncGenerator[T | Literal["keep-alive"], None]:
    """
    Yield ``source``'s items, and "keep-alive" after each ``interval_s``
    without one.

    One task drives ``source`` from start to end, so context variables a
    generator sets in one step (the turn's deadline, usage and stream-event
    scopes) are still set in its next. ``source``'s exception is raised
    here. However this generator ends (the source finished or failed, or
    the client went away and the response was cancelled), that task is
    cancelled and awaited and ``source`` closed: nothing keeps running.
    """

    # maxsize=1: the source runs at most one item ahead of the client.
    queue: asyncio.Queue[tuple[Literal["item", "error", "done"], object]] = asyncio.Queue(maxsize=1)

    async def pump() -> None:
        try:
            async for item in source:
                await queue.put(("item", item))
        except BaseException as exc:
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise  # cancelled from outside: the consumer is gone
            # Handed to the consumer, raised there; a CancelledError too,
            # or the consumer would wait for an item that never comes.
            await queue.put(("error", exc))
            return
        finally:
            # Cancelled while waiting at put(): the source is suspended at
            # its yield, so close it here, in its own task.
            aclose = getattr(source, "aclose", None)
            if aclose is not None:
                await aclose()
        await queue.put(("done", None))

    task = asyncio.create_task(pump(), name="chat-stream-pump")
    # asyncio.wait on one getter, not wait_for(queue.get()): on Python
    # 3.11 wait_for returns an item that arrives in the same tick as a
    # cancellation and drops the cancellation, and the consumer then sat
    # at its next yield while the pump ran on (the client had left).
    getter: asyncio.Future[tuple[Literal["item", "error", "done"], object]] | None = None
    try:
        while True:
            if getter is None:
                getter = asyncio.ensure_future(queue.get())
            done, _ = await asyncio.wait({getter}, timeout=interval_s)
            if not done:
                if task.done() and queue.empty():
                    # The pump ended without handing anything over (its
                    # source's close failed): raise that, don't wait on.
                    task.result()
                    return
                yield "keep-alive"
                continue
            kind, value = getter.result()
            getter = None
            if kind == "item":
                yield value  # type: ignore[misc]
            elif kind == "error":
                assert isinstance(value, BaseException)
                raise value
            else:
                return
    finally:
        if getter is not None:
            getter.cancel()
        if not task.done():
            task.cancel()
        with suppress(asyncio.CancelledError):
            await task


class ClosingStreamingResponse(StreamingResponse):
    """
    A StreamingResponse that closes its body generator when the response
    ends, however it ends.

    Starlette stops iterating the body when the client leaves (a failed
    send, or the response cancelled) but doesn't close it: the generator
    stays suspended at a yield until it is garbage-collected. The chat
    stream's turn runs in a task of its own (with_keepalive), so it would
    run on until then; closing the body here cancels it at once. Shielded:
    a cancelled response's scope would cancel the close itself.
    """

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            aclose = getattr(self.body_iterator, "aclose", None)
            if aclose is not None:
                with anyio.CancelScope(shield=True):
                    await aclose()
