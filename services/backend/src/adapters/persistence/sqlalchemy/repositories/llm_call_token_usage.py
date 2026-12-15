"""
llm_call_token_usage: insert per-call rows, read a user's queries and one
query's calls, prune by age. A query (one chat turn) is its request_id;
its usage is the SUM of its calls.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import and_, case, delete, func, insert, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.mixins import generate_prefixed_uuid_pk
from adapters.persistence.sqlalchemy.models.llm_call_token_usage import LLMCallTokenUsage
from adapters.persistence.sqlalchemy.repositories.base import BaseRepository
from core.quota import OWN_KEY_SOURCE, QUOTA_PROVIDERS
from core.token_usage import LLMCallTokenUsageDTO


@dataclass(frozen=True, slots=True)
class QueryTokenUsage:
    """One query's tokens: the SUM of its calls."""

    request_id: str
    conversation_id: str | None
    total_tokens: int
    # The part that counts toward the quota (remote providers, deployment keys).
    quota_tokens: int
    # The part on the user's own API key: recorded, not counted.
    own_key_tokens: int
    created_at: datetime
    by_model: dict[str, int] = field(default_factory=dict)


class LLMCallTokenUsageRepository(BaseRepository[LLMCallTokenUsage]):
    _model = LLMCallTokenUsage

    def __init__(self, *, session: AsyncSession) -> None:
        super().__init__(session=session)

    async def add_many(self, calls: Sequence[LLMCallTokenUsageDTO]) -> None:
        if not calls:
            return
        await self._session.execute(
            insert(LLMCallTokenUsage),
            [
                {
                    "id": generate_prefixed_uuid_pk(LLMCallTokenUsage._id_prefix),
                    "user_id": call.user_id,
                    "conversation_id": call.conversation_id,
                    "request_id": call.request_id,
                    "role": call.role,
                    "provider": call.provider,
                    "model": call.model,
                    "key_source": call.key_source,
                    "input_tokens": call.input_tokens,
                    "output_tokens": call.output_tokens,
                    "reasoning_tokens": call.reasoning_tokens,
                    "total_tokens": call.total_tokens,
                    "status": call.status,
                    "latency_ms": call.latency_ms,
                    "created_at": call.created_at,
                }
                for call in calls
            ],
        )

    async def queries_between(
        self,
        *,
        user_id: str,
        start: datetime,
        end: datetime,
        limit: int,
    ) -> tuple[list[QueryTokenUsage], int]:
        """
        The user's queries whose first call was in [start, end), newest
        first, at most ``limit`` of them, and how many there were.
        """

        table = LLMCallTokenUsage
        tokens = func.coalesce(table.total_tokens, 0)
        first_call = func.min(table.created_at)
        # core.quota.quota_call, in SQL.
        own_key = table.key_source == OWN_KEY_SOURCE
        counted = and_(
            table.provider.in_(QUOTA_PROVIDERS),
            or_(table.key_source.is_(None), table.key_source != OWN_KEY_SOURCE),
        )
        queries = (
            select(
                table.request_id,
                func.max(table.conversation_id).label("conversation_id"),
                func.sum(tokens).label("total_tokens"),
                func.sum(case((counted, tokens), else_=0)).label("quota_tokens"),
                func.sum(case((own_key, tokens), else_=0)).label("own_key_tokens"),
                first_call.label("created_at"),
            )
            .where(table.user_id == user_id, table.request_id.is_not(None))
            .group_by(table.request_id)
            .having(first_call >= start, first_call < end)
        )
        count = await self._session.scalar(select(func.count()).select_from(queries.subquery()))
        rows = (await self._session.execute(queries.order_by(first_call.desc()).limit(limit))).all()
        if not rows:
            return [], int(count or 0)

        by_model: dict[str, dict[str, int]] = defaultdict(dict)
        model_rows = await self._session.execute(
            select(table.request_id, table.model, func.sum(tokens))
            .where(table.user_id == user_id, table.request_id.in_([row[0] for row in rows]))
            .group_by(table.request_id, table.model)
        )
        for request_id, model, total in model_rows.all():
            by_model[request_id][model] = int(total)

        return [
            QueryTokenUsage(
                request_id=row.request_id,
                conversation_id=row.conversation_id,
                total_tokens=int(row.total_tokens),
                quota_tokens=int(row.quota_tokens),
                own_key_tokens=int(row.own_key_tokens),
                created_at=row.created_at,
                by_model=by_model[row.request_id],
            )
            for row in rows
        ], int(count or 0)

    async def calls_for_request(
        self,
        *,
        request_id: str,
        offset: int,
        limit: int,
    ) -> tuple[list[LLMCallTokenUsage], int]:
        """One query's calls in the order they were made."""

        condition = LLMCallTokenUsage.request_id == request_id
        total = await self._session.scalar(
            select(func.count()).select_from(LLMCallTokenUsage).where(condition)
        )
        calls = await self._session.scalars(
            select(LLMCallTokenUsage)
            .where(condition)
            .order_by(LLMCallTokenUsage.created_at, LLMCallTokenUsage.id)
            .offset(offset)
            .limit(limit)
        )
        return list(calls.all()), int(total or 0)

    async def delete_before(self, cutoff: datetime) -> int:
        """Delete calls made before ``cutoff`` (retention); returns how many."""

        result = await self._session.execute(
            delete(LLMCallTokenUsage).where(LLMCallTokenUsage.created_at < cutoff)
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def count_before(self, cutoff: datetime) -> int:
        total = await self._session.scalar(
            select(func.count())
            .select_from(LLMCallTokenUsage)
            .where(LLMCallTokenUsage.created_at < cutoff)
        )
        return int(total or 0)
