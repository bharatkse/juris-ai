"""
ModelCatalogCache: every global model (llm_provider_models) in memory, for
the role resolution at every turn start ("latest", a pick's status).

Reloaded after ttl_s, or at once when a sync or check anywhere notifies
llm_models_changed (wiring/runtime_settings.py listens; invalidate()). The
table is small (a few hundred rows at most), so one read loads all of it.
A failed read keeps the last catalog loaded (or an empty one before the
first), so a turn never fails on it: with an empty catalog a hosted
default falls back to the local model.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.observability.logger import get_logger
from adapters.persistence.sqlalchemy.repositories.llm_provider_model import (
    LLMProviderModelRepository,
    catalog_model,
)
from core.llm_models import ModelCatalog

logger = get_logger(__name__)

DEFAULT_TTL_S = 60.0


class ModelCatalogCache:
    def __init__(
        self,
        *,
        session_factory: Callable[[], AsyncSession],
        ttl_s: float = DEFAULT_TTL_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._session_factory = session_factory
        self._ttl_s = ttl_s
        self._clock = clock
        self._catalog = ModelCatalog()
        self._loaded_at: float | None = None
        self._lock = asyncio.Lock()

    async def catalog(self) -> ModelCatalog:
        if self._fresh():
            return self._catalog
        async with self._lock:
            if self._fresh():
                return self._catalog
            try:
                async with self._session_factory() as session:
                    rows = await LLMProviderModelRepository(session=session).list_all()
            except Exception as exc:
                logger.warning(
                    "The model catalog could not be read; using the last one loaded.",
                    extra={"operation": "llm_model_catalog", "error_type": type(exc).__name__},
                )
                return self._catalog
            self._catalog = ModelCatalog.of(catalog_model(row) for row in rows)
            self._loaded_at = self._clock()
            return self._catalog

    def invalidate(self, payload: str | None = None) -> None:
        """Reload on the next read (a NOTIFY callback: the payload names the provider)."""

        del payload
        self._loaded_at = None

    def _fresh(self) -> bool:
        return self._loaded_at is not None and self._clock() - self._loaded_at < self._ttl_s
