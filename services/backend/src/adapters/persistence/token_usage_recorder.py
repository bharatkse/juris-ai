"""
TokenUsageRecorder: stores each LLM call's token usage
(core/token_usage.py) without slowing the call that produced it.

record() is the sink main.py installs: it only puts the call on a bounded
in-memory queue. A background task writes batches, each as the restricted
app role:

1. the calls, one llm_call_token_usage row each;
2. the quota counters (user_token_quota_usage): per batch, the counted
   tokens summed per (user, daily|weekly, window start) and added in one
   atomic upsert. Counted: a call to a remote provider made for a user
   (core.quota.counts_toward_quota). The window is the call's own time in
   USAGE_QUOTA_TIMEZONE, so a batch spanning midnight splits correctly.

The two writes commit separately, so a failed counter write never loses
the call rows. Counters lag the calls by at most one batch window (~1 s);
the quota is a soft cap read at turn start, so that is fine.

Fail-open: a full queue or a failed write drops with a warning and a
metric (juris_ai_llm_call_token_usage_dropped_total{reason},
juris_ai_token_quota_errors_total{operation="write"}), never an error for
the chat turn. stop() (lifespan shutdown) lets the loop finish and writes
everything still queued; only a hard crash loses calls (at most the
current batch window).
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, tzinfo

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.observability.logger import get_logger
from adapters.observability.metrics import metrics
from adapters.persistence.sqlalchemy.repositories.llm_call_token_usage import (
    LLMCallTokenUsageRepository,
)
from adapters.persistence.sqlalchemy.repositories.user_token_quota_usage import (
    QuotaCounterKey,
    UserTokenQuotaUsageRepository,
)
from core.quota import QUOTA_WINDOWS, counts_toward_quota, window_start
from core.token_usage import LLMCallTokenUsageDTO

log = get_logger(__name__)

_OPERATION = "token_usage_recorder"


def quota_increments(calls: list[LLMCallTokenUsageDTO], tz: tzinfo) -> Counter[QuotaCounterKey]:
    """The counted tokens of ``calls``, summed per user and window."""

    increments: Counter[QuotaCounterKey] = Counter()
    for call in calls:
        if call.user_id is None or not call.total_tokens:
            continue
        if not counts_toward_quota(
            provider=call.provider, user_id=call.user_id, key_source=call.key_source
        ):
            continue
        for window in QUOTA_WINDOWS:
            key = QuotaCounterKey(
                user_id=call.user_id,
                window=window,
                window_start=window_start(window, call.created_at, tz),
            )
            increments[key] += call.total_tokens
    return increments


class TokenUsageRecorder:
    def __init__(
        self,
        *,
        session_factory: Callable[[], AsyncSession],
        timezone: tzinfo,
        max_queue: int = 10_000,
        batch_size: int = 200,
        flush_seconds: float = 1.0,
    ) -> None:
        self._session_factory = session_factory
        self._timezone = timezone
        self._queue: asyncio.Queue[LLMCallTokenUsageDTO] = asyncio.Queue(maxsize=max_queue)
        self._batch_size = batch_size
        self._flush_seconds = flush_seconds
        self._stopping = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def record(self, call: LLMCallTokenUsageDTO) -> None:
        """The sink: queue the call; never blocks, never raises."""

        try:
            self._queue.put_nowait(call)
        except asyncio.QueueFull:
            metrics.record_llm_call_token_usage_dropped(reason="queue_full", count=1)
            log.warning(
                "LLM call token usage dropped: the recorder is behind.",
                extra={"operation": _OPERATION, "provider": call.provider},
            )

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        """Let the loop finish its batch, then write everything still queued."""

        self._stopping.set()
        if self._task is not None:
            await self._task
            self._task = None
        while not self._queue.empty():
            await self._write(self._take(self._batch_size))

    async def _run(self) -> None:
        while not self._stopping.is_set():
            waiter = asyncio.ensure_future(self._queue.get())
            stopper = asyncio.ensure_future(self._stopping.wait())
            done, _ = await asyncio.wait({waiter, stopper}, return_when=asyncio.FIRST_COMPLETED)
            stopper.cancel()
            if waiter not in done:
                waiter.cancel()
                return
            first = waiter.result()
            # Let a burst of calls fill the batch, unless we're stopping.
            try:
                await asyncio.wait_for(self._stopping.wait(), timeout=self._flush_seconds)
            except TimeoutError:
                pass
            await self._write([first, *self._take(self._batch_size - 1)])

    def _take(self, count: int) -> list[LLMCallTokenUsageDTO]:
        batch: list[LLMCallTokenUsageDTO] = []
        while len(batch) < count and not self._queue.empty():
            batch.append(self._queue.get_nowait())
        return batch

    async def _write(self, batch: list[LLMCallTokenUsageDTO]) -> None:
        if not batch:
            return
        try:
            async with self._session_factory() as session:
                await LLMCallTokenUsageRepository(session=session).add_many(batch)
                await session.commit()
        except Exception as exc:
            metrics.record_llm_call_token_usage_dropped(reason="write_failed", count=len(batch))
            # Counts and the error type only: no call content.
            log.warning(
                "LLM call token usage not stored.",
                extra={
                    "operation": _OPERATION,
                    "count": len(batch),
                    "error_type": type(exc).__name__,
                },
            )

        increments = quota_increments(batch, self._timezone)
        if not increments:
            return
        try:
            async with self._session_factory() as session:
                await UserTokenQuotaUsageRepository(session=session).add_tokens(
                    increments, now=datetime.now(UTC)
                )
                await session.commit()
        except Exception as exc:
            metrics.record_token_quota_error(operation="write")
            log.warning(
                "Token quota counters not updated.",
                extra={
                    "operation": _OPERATION,
                    "counters": len(increments),
                    "error_type": type(exc).__name__,
                },
            )
