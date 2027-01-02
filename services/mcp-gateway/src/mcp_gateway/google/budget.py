"""
Our own count of requests to Google's server, shared by all gateway processes,
over the last 24 hours. At least as strict as Google's daily limit, whenever
that starts over. What can't be counted isn't sent.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from mcp_gateway.errors import RequestBudgetError, RequestCountError
from mcp_gateway.google.connections import DATABASE_ERRORS
from mcp_gateway.google.tables import vendor_requests

logger = logging.getLogger(__name__)

WINDOW = timedelta(hours=24)
_ALERT_AT = 0.8
# Of pg_advisory_xact_lock: "mcpgwbud", any constant no one else uses.
_LOCK = 0x6D63706777627564


class RequestBudget:
    def __init__(self, *, engine: AsyncEngine, budget: int, timeout_s: float) -> None:
        self._engine = engine
        self.budget = budget
        self._timeout_s = timeout_s

    async def reserve(self, *ids: str) -> None:
        """
        All or none. RequestBudgetError says when there is room again.
        RequestCountError if it can't be counted.
        """

        try:
            async with asyncio.timeout(self._timeout_s), self._engine.begin() as connection:
                await connection.execute(select(func.pg_advisory_xact_lock(_LOCK)))
                used = await _used(connection)
                over = used + len(ids) - self.budget
                if over > 0:
                    # When that many of the oldest no longer count.
                    oldest = await connection.scalar(
                        select(vendor_requests.c.requested_at)
                        .where(_counts())
                        .order_by(vendor_requests.c.requested_at)
                        .offset(over - 1)
                        .limit(1)
                    )
                    raise RequestBudgetError((oldest or datetime.now(UTC)) + WINDOW)
                await connection.execute(
                    insert(vendor_requests),
                    [{"id": request_id, "requested_at": datetime.now(UTC)} for request_id in ids],
                )
        except DATABASE_ERRORS as exc:
            _log_failure(exc)
            raise RequestCountError from None
        alert_at = self.budget * _ALERT_AT
        if used < alert_at <= used + len(ids):
            logger.error(
                "google_request_budget_high",
                extra={"fields": {"used": used + len(ids), "budget": self.budget}},
            )

    async def give_back(self, *ids: str) -> None:
        """Reserved, and never made. Never raises: then they count for a day."""

        try:
            async with asyncio.timeout(self._timeout_s), self._engine.begin() as connection:
                await connection.execute(
                    delete(vendor_requests).where(vendor_requests.c.id.in_(ids))
                )
        except DATABASE_ERRORS as exc:
            _log_failure(exc)

    async def used(self) -> int | None:
        """None if it can't be read."""

        try:
            async with asyncio.timeout(self._timeout_s), self._engine.connect() as connection:
                return await _used(connection)
        except DATABASE_ERRORS:
            return None


async def made_now(connection: AsyncConnection, request_id: str) -> None:
    """A request reserved earlier is made in this transaction's send."""

    await connection.execute(
        update(vendor_requests)
        .where(vendor_requests.c.id == request_id)
        .values(requested_at=func.now())
    )


def _counts():  # type: ignore[no-untyped-def]
    return vendor_requests.c.requested_at > func.now() - WINDOW


async def _used(connection: AsyncConnection) -> int:
    return (
        await connection.scalar(select(func.count()).select_from(vendor_requests).where(_counts()))
        or 0
    )


def _log_failure(exc: Exception) -> None:
    logger.error(
        "google_requests_not_counted", extra={"fields": {"error_type": type(exc).__name__}}
    )
