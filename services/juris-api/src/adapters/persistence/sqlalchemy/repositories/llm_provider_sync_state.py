"""
llm_provider_sync_state: each provider's last model-list sync. Written by
LLMModelSyncService, read by the providers view. Never commits.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects import postgresql, sqlite

from adapters.persistence.sqlalchemy.models.llm_provider_sync_state import LLMProviderSyncState
from adapters.persistence.sqlalchemy.repositories.base import BaseRepository


class LLMProviderSyncStateRepository(BaseRepository[LLMProviderSyncState]):
    _model = LLMProviderSyncState

    async def list_all(self) -> dict[str, LLMProviderSyncState]:
        result = await self._session.execute(select(LLMProviderSyncState))
        return {row.provider: row for row in result.scalars().all()}

    async def record(self, *, provider: str, at: datetime, error: str | None) -> None:
        dialect = postgresql if self._session.bind.dialect.name == "postgresql" else sqlite
        statement = dialect.insert(LLMProviderSyncState).values(
            provider=provider, last_synced_at=at, last_sync_error=error
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[LLMProviderSyncState.provider],
                set_={"last_synced_at": at, "last_sync_error": error},
            )
        )
