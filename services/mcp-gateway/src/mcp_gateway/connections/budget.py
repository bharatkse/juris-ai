"""
Our own count of an integration's requests to its vendor, shared by all gateway
processes, over the last 24 hours. At least as strict as a daily limit of the
vendor, whenever that starts over. What can't be counted isn't sent.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import ColumnElement, and_, delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from mcp_gateway.connections.store import DATABASE_ERRORS
from mcp_gateway.connections.tables import vendor_requests
from mcp_gateway.errors import RequestBudgetError, RequestCountError

logger = logging.getLogger(__name__)

WINDOW = timedelta(hours=24)
_ALERT_AT = 0.8
# Of pg_advisory_xact_lock: "mcpgwbud", any constant no one else uses.
_LOCK = 0x6D63706777627564


class RequestBudget:
    def __init__(
        self, *, integration: str, engine: AsyncEngine, budget: int, timeout_s: float
    ) -> None:
        self._integration = integration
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
                used = await self._used(connection)
                over = used + len(ids) - self.budget
                if over > 0:
                    # When that many of the oldest no longer count.
                    oldest = await connection.scalar(
                        select(vendor_requests.c.requested_at)
                        .where(self._counts())
                        .order_by(vendor_requests.c.requested_at)
                        .offset(over - 1)
                        .limit(1)
                    )
                    raise RequestBudgetError((oldest or datetime.now(UTC)) + WINDOW)
                await connection.execute(
                    insert(vendor_requests),
                    [
                        {
                            "id": request_id,
                            "integration": self._integration,
                            "requested_at": datetime.now(UTC),
                        }
                        for request_id in ids
                    ],
                )
        except DATABASE_ERRORS as exc:
            self._log_failure(exc)
            raise RequestCountError from None
        alert_at = self.budget * _ALERT_AT
        if used < alert_at <= used + len(ids):
            logger.error(
                "vendor_request_budget_high",
                extra={
                    "fields": {
                        "integration": self._integration,
                        "used": used + len(ids),
                        "budget": self.budget,
                    }
                },
            )

    async def give_back(self, *ids: str) -> None:
        """Reserved, and never made. Never raises: then they count for a day."""

        try:
            async with asyncio.timeout(self._timeout_s), self._engine.begin() as connection:
                await connection.execute(
                    delete(vendor_requests).where(vendor_requests.c.id.in_(ids))
                )
        except DATABASE_ERRORS as exc:
            self._log_failure(exc)

    async def used(self) -> int | None:
        """None if it can't be read."""

        try:
            async with asyncio.timeout(self._timeout_s), self._engine.connect() as connection:
                return await self._used(connection)
        except DATABASE_ERRORS:
            return None

    def _counts(self) -> ColumnElement[bool]:
        return and_(
            vendor_requests.c.integration == self._integration,
            vendor_requests.c.requested_at > func.now() - WINDOW,
        )

    async def _used(self, connection: AsyncConnection) -> int:
        return (
            await connection.scalar(
                select(func.count()).select_from(vendor_requests).where(self._counts())
            )
            or 0
        )

    def _log_failure(self, exc: Exception) -> None:
        logger.error(
            "vendor_requests_not_counted",
            extra={"fields": {"integration": self._integration, "error_type": type(exc).__name__}},
        )


async def made_now(connection: AsyncConnection, request_id: str) -> None:
    """A request reserved earlier is made in this transaction's send."""

    await connection.execute(
        update(vendor_requests)
        .where(vendor_requests.c.id == request_id)
        .values(requested_at=func.now())
    )
