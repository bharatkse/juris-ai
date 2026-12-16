"""
The global model list (llm_provider_models), kept in step with each
provider's own: LLMModelSyncService.

- A run, per provider: sync (fetch the provider's model list: Groq/xAI
  GET /models with the shared key, Ollama /api/tags; drop non-chat models
  by LLM_MODEL_EXCLUDE_PATTERNS; add new ones as needs_check, retire the
  ones no longer listed), then check every needs_check model, one at a
  time and at most CHECKS_PER_MINUTE a minute (listed, then one tiny
  structured call, bounded by the provider's check_timeout_s). Only ready
  models can be picked.
- One runner per provider across every worker and process: a Postgres
  advisory lock (AdvisoryLock); a run that doesn't get it skips. So the
  check pace is global, and taken from the checked_at of the provider's
  models in the database, not from memory.
- Nothing is queued in memory: the queue is the needs_check rows. A run at
  startup checks whatever a worker that died mid-check left behind.
- A failed sync (no key, 401, 429, timeout) changes no model: it records
  an error code and the time in llm_provider_sync_state.
- Runs when a provider's key is set or replaced, on "Refresh models",
  "Re-check", at startup, and from `make llm-models-sync` (no scheduler).
  Background runs start in a fresh context: the calls carry no user
  (llm_call_token_usage user_id NULL, role internal) and count toward no
  one's quota, whoever clicked.
- Every model write commits with an llm_models_changed notification, so
  every worker drops its cached catalog.
"""

from __future__ import annotations

import asyncio
import contextvars
from collections.abc import Awaitable, Callable, Coroutine, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.observability.logger import get_logger
from adapters.persistence.sqlalchemy.repositories.llm_provider_model import (
    LLMProviderModelRepository,
)
from adapters.persistence.sqlalchemy.repositories.llm_provider_sync_state import (
    LLMProviderSyncStateRepository,
)
from application.services.llm_credentials import check_error
from config.llm_providers import LLMProviderInfo
from core.enums import LLMProviderEnum
from core.exceptions.client import ClientError
from core.exceptions.credentials import LLMCredentialMissingError
from core.llm_models import (
    ListedModel,
    ModelCheckErrorEnum,
    ModelNotListedError,
    ModelStatusEnum,
    excluded,
)
from core.utils.datetime import utcnow

logger = get_logger(__name__)

CHECKS_PER_MINUTE = 5
_MINUTE = 60.0


class ModelLister(Protocol):
    async def list_models(self, provider: LLMProviderEnum) -> list[ListedModel]:
        """The provider's model list; raises a sanitized client error."""
        ...


class ModelChecker(Protocol):
    async def check(self, provider: LLMProviderEnum, model: str) -> None:
        """Raises ModelNotListedError or a client error; returns when the model works."""
        ...


class RunnerLock(Protocol):
    def hold(self, name: str) -> AbstractAsyncContextManager[bool]: ...


class RunOutcomeEnum(StrEnum):
    SYNCED = "synced"  # the list was fetched and applied
    SYNC_FAILED = "sync_failed"  # the list couldn't be fetched: models unchanged
    SKIPPED = "skipped"  # another worker is running this provider


@dataclass(frozen=True, slots=True)
class SyncResult:
    outcome: RunOutcomeEnum
    added: int = 0
    retired: int = 0
    error: ModelCheckErrorEnum | None = None


class LLMModelSyncService:
    def __init__(
        self,
        *,
        session_factory: Callable[[], AsyncSession],
        lister: ModelLister,
        checker: ModelChecker,
        lock: RunnerLock,
        providers: Mapping[str, LLMProviderInfo],
        exclude_patterns: Sequence[str],
        on_changed: Callable[[str], None],
        checks_per_minute: int = CHECKS_PER_MINUTE,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._session_factory = session_factory
        self._lister = lister
        self._checker = checker
        self._lock = lock
        self._providers = providers
        self._exclude = tuple(exclude_patterns)
        self._on_changed = on_changed
        self._checks_per_minute = checks_per_minute
        self._sleep = sleep
        self._now = now
        self._tasks: set[asyncio.Task[None]] = set()

    # -- entry points ------------------------------------------------------------

    async def run(self, provider: str, *, sync: bool = True) -> SyncResult:
        """Sync (unless ``sync`` is False), then check every needs_check model."""

        return await self._run(LLMProviderEnum(provider), sync=sync, synced=None)

    async def run_all(self, *, sync: bool = True) -> dict[str, SyncResult]:
        """Every provider at once (startup, the CLI): providers don't share a runner."""

        names = list(self._providers)
        results = await asyncio.gather(*(self.run(name, sync=sync) for name in names))
        return dict(zip(names, results, strict=True))

    async def refresh(self, provider: str) -> SyncResult:
        """
        Sync now and check in the background: returns once the list is
        applied (or the sync failed, or another worker is running it); the
        checks go on after.
        """

        synced: asyncio.Future[SyncResult] = asyncio.get_running_loop().create_future()
        self._spawn(self._run(LLMProviderEnum(provider), sync=True, synced=synced))
        return await synced

    def start(self, provider: str, *, sync: bool = True) -> None:
        """Run in the background (a key was set, a model re-check asked for)."""

        self._spawn(self._run(LLMProviderEnum(provider), sync=sync, synced=None))

    def start_all(self) -> None:
        """Every provider in the background (startup)."""

        for name in self._providers:
            self.start(name)

    async def aclose(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    # -- the run -------------------------------------------------------------------

    def _spawn(self, run: Coroutine[Any, Any, SyncResult]) -> None:
        async def logged() -> None:
            try:
                await run
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception(
                    "Model list run failed.",
                    extra={"operation": "llm_model_sync", "error_type": type(exc).__name__},
                )

        # A fresh context: no request context (so no user is charged for
        # the calls), no deadline, no usage meter of whoever asked.
        task = asyncio.create_task(logged(), context=contextvars.Context())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(
        self,
        provider: LLMProviderEnum,
        *,
        sync: bool,
        synced: asyncio.Future[SyncResult] | None,
    ) -> SyncResult:
        result = SyncResult(outcome=RunOutcomeEnum.SKIPPED)
        try:
            async with self._lock.hold(provider.value) as held:
                if not held:
                    logger.info(
                        "Model list run skipped: another worker is running this provider.",
                        extra={"operation": "llm_model_sync", "provider": provider.value},
                    )
                    return result
                if sync:
                    result = await self._sync(provider)
                if synced is not None and not synced.done():
                    synced.set_result(result)
                await self._drain(provider)
                return result
        finally:
            if synced is not None and not synced.done():
                synced.set_result(result)

    async def _sync(self, provider: LLMProviderEnum) -> SyncResult:
        info = self._providers[provider.value]
        try:
            async with asyncio.timeout(info.check_timeout_s):
                listed = await self._lister.list_models(provider)
        except (ClientError, LLMCredentialMissingError, TimeoutError) as exc:
            error = check_error(exc)
            async with self._session_factory() as session:
                await LLMProviderSyncStateRepository(session=session).record(
                    provider=provider.value, at=self._now(), error=error.value
                )
                await session.commit()
            logger.warning(
                "Model list sync failed; the models are unchanged.",
                extra={
                    "operation": "llm_model_sync",
                    "provider": provider.value,
                    "error_code": error.value,
                },
            )
            return SyncResult(outcome=RunOutcomeEnum.SYNC_FAILED, error=error)

        chat_models = [item for item in listed if not excluded(item.model, self._exclude)]
        async with self._session_factory() as session:
            models = LLMProviderModelRepository(session=session)
            added, retired = await models.apply_listing(
                provider=provider.value, listed=chat_models, now=self._now()
            )
            await LLMProviderSyncStateRepository(session=session).record(
                provider=provider.value, at=self._now(), error=None
            )
            await models.notify_changed(provider=provider.value)
            await session.commit()
        self._on_changed(provider.value)
        logger.info(
            "Model list synced.",
            extra={
                "operation": "llm_model_sync",
                "provider": provider.value,
                "listed": len(listed),
                "excluded": len(listed) - len(chat_models),
                "added": added,
                "retired": retired,
            },
        )
        return SyncResult(outcome=RunOutcomeEnum.SYNCED, added=added, retired=retired)

    async def _drain(self, provider: LLMProviderEnum) -> None:
        """Check the provider's needs_check models, oldest first, at the global pace."""

        while True:
            async with self._session_factory() as session:
                row = await LLMProviderModelRepository(session=session).next_to_check(
                    provider.value
                )
                if row is None:
                    return
                model_id, model = row.id, row.model
            await self._pace(provider)
            status, detail = await self._check(provider, model)
            async with self._session_factory() as session:
                models = LLMProviderModelRepository(session=session)
                await models.set_status(
                    model_id, status=status, detail=detail, checked_at=self._now()
                )
                await models.notify_changed(provider=provider.value)
                await session.commit()
            self._on_changed(provider.value)
            logger.info(
                "Model checked.",
                extra={
                    "operation": "llm_model_check",
                    "provider": provider.value,
                    "status": status.value,
                    "status_detail": detail,
                },
            )

    async def _pace(self, provider: LLMProviderEnum) -> None:
        """Wait until fewer than checks_per_minute of the provider's checks are in the last minute."""

        async with self._session_factory() as session:
            recent = await LLMProviderModelRepository(session=session).checks_since(
                provider.value, since=self._now() - timedelta(seconds=_MINUTE)
            )
        if len(recent) < self._checks_per_minute:
            return
        free_at = recent[-self._checks_per_minute] + timedelta(seconds=_MINUTE)
        wait = (free_at - self._now()).total_seconds()
        if wait > 0:
            await self._sleep(wait)

    async def _check(
        self, provider: LLMProviderEnum, model: str
    ) -> tuple[ModelStatusEnum, str | None]:
        try:
            async with asyncio.timeout(self._providers[provider.value].check_timeout_s):
                await self._checker.check(provider, model)
        except ModelNotListedError:
            return ModelStatusEnum.FAILED, ModelCheckErrorEnum.MODEL_NOT_FOUND.value
        except (ClientError, LLMCredentialMissingError, TimeoutError) as exc:
            return ModelStatusEnum.FAILED, check_error(exc).value
        return ModelStatusEnum.READY, None
