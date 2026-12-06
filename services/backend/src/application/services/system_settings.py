"""
Admin runtime settings (system_settings): list, change, reset, and test
the local LLM connection.

Owns its transaction: the value, its audit row and the change
notification commit together, then RuntimeSettingsService re-reads so this
worker applies the change at once (other workers on NOTIFY or their TTL).
Every write is validated against the registry, including the cross-key
rules, before anything is stored; secrets are masked in responses, logs
and audit rows. Authorization (the manage_settings permission) is checked
by the API dependency before this service is reached.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol

from adapters.clients.llm.local import OllamaProbeResult, probe_ollama
from adapters.observability.logger import get_logger
from adapters.persistence.sqlalchemy.repositories.system_setting import SystemSettingRepository
from application.services.base import BaseService
from config.runtime_settings import (
    REGISTRY,
    EffectiveSetting,
    mask,
    spec_for,
    validate_combination,
)
from core.exceptions.settings import (
    SettingLockedError,
    SettingVersionConflictError,
    SettingWriteRateLimitedError,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from config.settings import Settings
    from core.runtime_config import RuntimeConfig

logger = get_logger(__name__)

# Writes one admin may make per window (process-local; see docs).
WRITE_LIMIT = 20
WRITE_WINDOW_SECONDS = 60.0


class RuntimeSettingsPort(Protocol):
    """What this service needs from wiring's RuntimeSettingsService."""

    @property
    def settings(self) -> Settings: ...

    @property
    def locked_keys(self) -> frozenset[str]: ...

    def effective(self) -> dict[str, EffectiveSetting]: ...

    def current(self) -> RuntimeConfig: ...

    async def refresh(self) -> RuntimeConfig: ...


@dataclass(frozen=True, slots=True)
class SettingView:
    key: str
    value: Any
    default_value: Any
    value_type: str
    description: str
    source: str
    requires_restart: bool
    locked: bool
    version: int
    is_secret: bool
    choices: tuple[str, ...]
    minimum: float | None
    maximum: float | None
    updated_by: str | None
    updated_at: datetime | None


class WriteRateLimiter:
    """Sliding-window count of settings writes per user."""

    def __init__(self, *, limit: int, window_seconds: float) -> None:
        self._limit = limit
        self._window = window_seconds
        self._writes: dict[str, deque[float]] = defaultdict(deque)

    def check(self, user_id: str, *, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        writes = self._writes[user_id]
        while writes and now - writes[0] >= self._window:
            writes.popleft()
        if len(writes) >= self._limit:
            raise SettingWriteRateLimitedError(
                retry_after_seconds=max(1, int(self._window - (now - writes[0])) + 1)
            )
        writes.append(now)


write_limiter = WriteRateLimiter(limit=WRITE_LIMIT, window_seconds=WRITE_WINDOW_SECONDS)


class SystemSettingsService(BaseService):
    def __init__(
        self,
        session: AsyncSession,
        *,
        runtime: RuntimeSettingsPort,
        limiter: WriteRateLimiter = write_limiter,
    ) -> None:
        super().__init__(session)
        self._runtime = runtime
        self._repository = SystemSettingRepository(session=session)
        self._limiter = limiter

    # -- reads ---------------------------------------------------------------

    def list(self) -> list[SettingView]:
        effective = self._runtime.effective()
        return [_view(effective[key]) for key in REGISTRY]

    def get(self, key: str) -> SettingView:
        spec_for(key)
        return _view(self._runtime.effective()[key])

    # -- writes --------------------------------------------------------------

    async def update(
        self,
        *,
        key: str,
        value: Any,
        expected_version: int,
        user_id: str,
        request_id: str | None,
    ) -> SettingView:
        spec = spec_for(key)
        if key in self._runtime.locked_keys:
            raise SettingLockedError(key=key)
        self._limiter.check(user_id)

        new_value = spec.validate(value)
        await self._runtime.refresh()
        effective = self._runtime.effective()
        current = effective[key]
        values = {name: setting.value for name, setting in effective.items()}
        values[key] = new_value
        validate_combination(values, settings=self._runtime.settings)

        version = await self._repository.write(
            key=key,
            value=new_value,
            value_type=spec.value_type,
            description=spec.description,
            is_secret=spec.is_secret,
            expected_version=expected_version,
            updated_by=user_id,
        )
        if version is None:
            await self.session.rollback()
            raise SettingVersionConflictError(
                key=key, expected=expected_version, current=current.version
            )

        await self._record(
            key=key,
            old=current.value if current.source == "db" else None,
            new=new_value,
            user_id=user_id,
            request_id=request_id,
            action="set",
        )
        return _view(self._runtime.effective()[key])

    async def reset(
        self,
        *,
        key: str,
        expected_version: int,
        user_id: str,
        request_id: str | None,
    ) -> SettingView:
        """Delete the stored value, so the env/default value applies again."""

        spec_for(key)
        if key in self._runtime.locked_keys:
            raise SettingLockedError(key=key)
        self._limiter.check(user_id)

        await self._runtime.refresh()
        effective = self._runtime.effective()
        current = effective[key]
        if current.source != "db":
            return _view(current)

        values = {name: setting.value for name, setting in effective.items()}
        values[key] = current.bootstrap_value
        validate_combination(values, settings=self._runtime.settings)

        if not await self._repository.remove(key=key, expected_version=expected_version):
            await self.session.rollback()
            raise SettingVersionConflictError(
                key=key, expected=expected_version, current=current.version
            )

        await self._record(
            key=key,
            old=current.value,
            new=None,
            user_id=user_id,
            request_id=request_id,
            action="reset",
        )
        return _view(self._runtime.effective()[key])

    async def _record(
        self,
        *,
        key: str,
        old: Any,
        new: Any,
        user_id: str,
        request_id: str | None,
        action: str,
    ) -> None:
        spec = spec_for(key)
        await self._repository.add_audit(
            key=key,
            old_value=mask(spec, old),
            new_value=mask(spec, new),
            changed_by=user_id,
            request_id=request_id,
        )
        await self._repository.notify_changed(key=key)
        await self.session.commit()
        await self._runtime.refresh()

        logger.info(
            "Runtime setting changed.",
            extra={
                "operation": "system_setting_write",
                "action": action,
                "key": key,
                "old_value": mask(spec, old),
                "new_value": mask(spec, new),
                "changed_by": user_id,
                "request_id": request_id,
                "requires_restart": spec.requires_restart,
            },
        )

    # -- local LLM check -----------------------------------------------------

    async def test_local_llm(
        self,
        *,
        base_url: str | None,
        model: str | None,
        timeout_seconds: float = 5.0,
    ) -> OllamaProbeResult:
        """Probe an Ollama URL and model without saving anything."""

        config = self._runtime.current()
        url = spec_for("llm.local.base_url").validate(base_url or config.local_base_url)
        name = spec_for("llm.local.model").validate(model or config.local_model)
        return await probe_ollama(base_url=url, model=name, timeout_seconds=timeout_seconds)


def _view(setting: EffectiveSetting) -> SettingView:
    spec = setting.spec
    return SettingView(
        key=spec.key,
        value=mask(spec, setting.value),
        default_value=mask(spec, setting.bootstrap_value),
        value_type=spec.value_type,
        description=spec.description,
        source=setting.source,
        requires_restart=spec.requires_restart,
        locked=setting.locked,
        version=setting.version,
        is_secret=spec.is_secret,
        choices=spec.choices,
        minimum=spec.minimum,
        maximum=spec.maximum,
        updated_by=setting.updated_by,
        updated_at=setting.updated_at,
    )
