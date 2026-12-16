"""
llm_provider_models: the global models per provider. Written by
LLMModelSyncService (upsert from the provider's list, retire the missing,
store check results) and read through ModelCatalogCache for the role
resolution. Never commits.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime

from sqlalchemy import func, select, text, update

from adapters.persistence.sqlalchemy.models.llm_provider_model import LLMProviderModel
from adapters.persistence.sqlalchemy.repositories.base import BaseRepository
from core.llm_models import CatalogModel, ListedModel, ModelStatusEnum
from core.utils.datetime import utcnow

# Postgres channel a model write notifies, so every API worker drops its
# cached catalog (wiring/runtime_settings.py listens). Payload: the provider.
LLM_MODELS_CHANNEL = "llm_models_changed"


def catalog_model(row: LLMProviderModel) -> CatalogModel:
    return CatalogModel(
        id=row.id,
        provider=row.provider,
        model=row.model,
        status=ModelStatusEnum(row.status),
        provider_created_at=row.provider_created_at,
    )


class LLMProviderModelRepository(BaseRepository[LLMProviderModel]):
    _model = LLMProviderModel

    async def list_all(self) -> list[LLMProviderModel]:
        result = await self._session.execute(
            select(LLMProviderModel).order_by(LLMProviderModel.provider, LLMProviderModel.model)
        )
        return list(result.scalars().all())

    async def list_for(self, provider: str) -> list[LLMProviderModel]:
        result = await self._session.execute(
            select(LLMProviderModel)
            .where(LLMProviderModel.provider == provider)
            .order_by(LLMProviderModel.model)
        )
        return list(result.scalars().all())

    async def get(self, model_id: str) -> LLMProviderModel | None:
        return await self._session.get(LLMProviderModel, model_id)

    async def apply_listing(
        self, *, provider: str, listed: Iterable[ListedModel], now: datetime | None = None
    ) -> tuple[int, int]:
        """
        Make the provider's rows match its model list: a new model is added
        as needs_check, a retired one that is listed again goes back to
        needs_check, every listed one is seen now (its date refreshed); a
        row no longer listed is retired (kept). Returns (added, retired).
        """

        seen_at = now or utcnow()
        by_model = {row.model: row for row in await self.list_for(provider)}
        names = set()
        added = 0
        for item in listed:
            names.add(item.model)
            row = by_model.get(item.model)
            if row is None:
                self._session.add(
                    LLMProviderModel(
                        provider=provider,
                        model=item.model,
                        provider_created_at=item.created_at,
                        status=ModelStatusEnum.NEEDS_CHECK.value,
                        first_seen_at=seen_at,
                        last_seen_at=seen_at,
                    )
                )
                added += 1
                continue
            row.last_seen_at = seen_at
            row.provider_created_at = item.created_at
            if row.status == ModelStatusEnum.RETIRED:
                row.status = ModelStatusEnum.NEEDS_CHECK.value
                row.status_detail = None
        retired = 0
        for name, row in by_model.items():
            if name not in names and row.status != ModelStatusEnum.RETIRED:
                row.status = ModelStatusEnum.RETIRED.value
                row.status_detail = None
                retired += 1
        await self._session.flush()
        return added, retired

    async def next_to_check(self, provider: str) -> LLMProviderModel | None:
        """The provider's oldest needs_check model (first seen first)."""

        result = await self._session.execute(
            select(LLMProviderModel)
            .where(
                LLMProviderModel.provider == provider,
                LLMProviderModel.status == ModelStatusEnum.NEEDS_CHECK.value,
            )
            .order_by(LLMProviderModel.first_seen_at, LLMProviderModel.id)
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def checks_since(self, provider: str, *, since: datetime) -> list[datetime]:
        """When the provider's models were checked since ``since``, oldest first."""

        result = await self._session.execute(
            select(LLMProviderModel.checked_at)
            .where(LLMProviderModel.provider == provider, LLMProviderModel.checked_at >= since)
            .order_by(LLMProviderModel.checked_at)
        )
        # Aware (SQLite returns naive values; they are stored as UTC).
        return [
            value if value.tzinfo is not None else value.replace(tzinfo=UTC)
            for value in result.scalars().all()
            if value is not None
        ]

    async def set_status(
        self,
        model_id: str,
        *,
        status: ModelStatusEnum,
        detail: str | None,
        checked_at: datetime | None,
    ) -> None:
        await self._session.execute(
            update(LLMProviderModel)
            .where(LLMProviderModel.id == model_id)
            .values(status=status.value, status_detail=detail, checked_at=checked_at)
        )

    async def request_check(self, model_id: str) -> bool:
        """Mark a model for a check again (not a retired one). False when there is none."""

        result = await self._session.execute(
            update(LLMProviderModel)
            .where(
                LLMProviderModel.id == model_id,
                LLMProviderModel.status != ModelStatusEnum.RETIRED.value,
            )
            .values(status=ModelStatusEnum.NEEDS_CHECK.value, status_detail=None)
            .returning(LLMProviderModel.id)
        )
        return result.scalar_one_or_none() is not None

    async def count_needs_check(self, provider: str) -> int:
        result = await self._session.execute(
            select(func.count())
            .select_from(LLMProviderModel)
            .where(
                LLMProviderModel.provider == provider,
                LLMProviderModel.status == ModelStatusEnum.NEEDS_CHECK.value,
            )
        )
        return int(result.scalar_one())

    async def notify_changed(self, *, provider: str) -> None:
        """
        Tell every worker the provider's models changed (delivered on
        commit). A no-op elsewhere (SQLite in unit tests).
        """

        if self._session.bind.dialect.name != "postgresql":
            return
        await self._session.execute(
            text("SELECT pg_notify(:channel, :payload)"),
            {"channel": LLM_MODELS_CHANNEL, "payload": provider},
        )
