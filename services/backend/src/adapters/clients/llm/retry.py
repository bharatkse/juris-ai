"""
Deadline-aware retry waits for hosted LLM providers (Groq, xAI).

Retries are done by the clients, not their SDKs: an SDK sleeps through any
retry-after (19 s observed from Groq on 2026-12-04) whether or not the
turn has that long left. Here a wait is taken only if it, plus one useful
attempt, fits in core.deadline.remaining_seconds(). Which errors are
retryable stays with each client; this module only decides how long to
wait, or that the caller should give up.
"""

from __future__ import annotations

from adapters.observability.logger import get_logger
from core.deadline import remaining_seconds

log = get_logger(__name__)

MAX_RETRIES = 2
BACKOFF_SECONDS = (1.0, 2.0)
MIN_ATTEMPT_SECONDS = 3.0
# Upper bound on one wait when no deadline is set (e.g. scripts).
NO_DEADLINE_MAX_WAIT_SECONDS = 30.0


def retry_after_seconds(exc: BaseException) -> float | None:
    """The provider's retry-after header on the error's response, if any."""

    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    value = headers.get("retry-after")
    if value is None:
        return None
    try:
        return max(float(value), 0.0)
    except ValueError:
        return None


def retry_wait(
    *,
    provider: str,
    exc: BaseException,
    attempt: int,
    immediate: bool = False,
) -> float | None:
    """
    Seconds to wait before retry number attempt + 1, or None when the
    retry budget or the deadline is used up (the caller re-raises).

    ``immediate``: retry with no wait (a sampling failure such as Groq's
    json_validate_failed). Otherwise retry-after when the provider sent
    it, else BACKOFF_SECONDS.
    """

    retry_after = retry_after_seconds(exc)
    wait = (
        0.0
        if immediate
        else retry_after
        if retry_after is not None
        else BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)]
    )
    left = remaining_seconds()
    budget = left if left is not None else NO_DEADLINE_MAX_WAIT_SECONDS
    if attempt + 1 > MAX_RETRIES or wait + MIN_ATTEMPT_SECONDS > budget:
        log.warning(
            "LLM provider call not retried: retry budget or deadline exhausted.",
            extra={
                "operation": f"{provider}_retry_skipped",
                "provider": provider,
                "error_type": type(exc).__name__,
                "attempt": attempt + 1,
                "retry_after_seconds": retry_after,
                "time_left_seconds": None if left is None else round(left, 1),
            },
        )
        return None
    log.warning(
        "LLM provider call failed; retrying within the deadline.",
        extra={
            "operation": f"{provider}_retry",
            "provider": provider,
            "error_type": type(exc).__name__,
            "attempt": attempt + 1,
            "wait_seconds": wait,
            "time_left_seconds": None if left is None else round(left, 1),
        },
    )
    return wait
