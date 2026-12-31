"""
RuntimeSettingsService: the one place that reads runtime settings from the
database (system_settings, registry in config/runtime_settings.py).

- Loads every key at startup and caches the effective values in memory
  (database over env over code default; RUNTIME_SETTINGS_LOCKED keys ignore
  the database).
- Serves them for RUNTIME_SETTINGS_TTL_S, then re-reads on the next
  ``snapshot()``. A write calls ``refresh()`` on the worker that made it,
  and Postgres LISTEN/NOTIFY (channel ``system_settings_changed``) marks
  every other worker's cache stale at once.
- If the database can't be read, keeps serving the last-known-good values
  and logs a warning: a config read never fails a request.
- Installs itself as core.runtime_config's provider; AIOrchestrator pins one
  ``snapshot()`` per turn.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from adapters.observability.error_text import error_text
from adapters.observability.logger import get_logger
from adapters.persistence.sqlalchemy.repositories.system_setting import (
    SETTINGS_CHANNEL,
    SystemSettingRepository,
)
from config.runtime_settings import (
    EffectiveSetting,
    resolve,
    to_runtime_config,
    validate_combination,
)
from core.exceptions.settings import SettingValidationError
from core.runtime_config import RuntimeConfig, install_runtime_config_provider

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from config.settings import Settings

log = get_logger(__name__)

ChangeListener = Callable[[RuntimeConfig, RuntimeConfig], Awaitable[None] | None]
# Called with a NOTIFY payload, or None after a reconnect (anything may
# have changed while the connection was down).
NotifyCallback = Callable[[str | None], None]

# Seconds between attempts to re-open the LISTEN connection.
_LISTEN_RETRY_SECONDS = 5.0


class RuntimeSettingsService:
    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: Callable[[], AsyncSession],
        ttl_seconds: float,
        listen_dsn: str | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._ttl = ttl_seconds
        self._listen_dsn = listen_dsn
        self._clock = clock
        self._locked = settings.features.locked_keys
        # Bootstrap values until the first successful read.
        self._effective = resolve(settings=settings, db_values={}, locked=self._locked)
        self._config = to_runtime_config(self._values(self._effective))
        self._loaded_at: float | None = None
        self._stale = True
        self._refresh_lock = asyncio.Lock()
        self._listeners: list[ChangeListener] = []
        self._notify_callbacks: dict[str, NotifyCallback] = {}
        self._listen_task: asyncio.Task[None] | None = None

    @property
    def settings(self) -> Settings:
        return self._settings

    @property
    def locked_keys(self) -> frozenset[str]:
        return self._locked

    # -- lifecycle -----------------------------------------------------------

    async def start(self) -> None:
        """First load, provider install, and (on Postgres) the LISTEN task."""

        await self.refresh()
        install_runtime_config_provider(self.current)
        if self._listen_dsn:
            self._listen_task = asyncio.create_task(self._listen())

    async def stop(self) -> None:
        install_runtime_config_provider(None)
        if self._listen_task is not None:
            self._listen_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._listen_task

    def on_notify(self, channel: str, callback: NotifyCallback) -> None:
        """
        Also LISTEN on ``channel`` over the same connection, calling
        ``callback(payload)`` for each notification (and ``callback(None)``
        after a reconnect). Register before ``start()``. Used by the
        provider credential store (channel llm_credentials_changed).
        """

        if self._listen_task is not None:
            raise RuntimeError("Register NOTIFY callbacks before start().")
        self._notify_callbacks[channel] = callback

    def on_change(self, listener: ChangeListener) -> None:
        """Call ``listener(old, new)`` after a refresh that changed the config."""

        self._listeners.append(listener)

    # -- reads ---------------------------------------------------------------

    def current(self) -> RuntimeConfig:
        """The cached config, without touching the database."""

        return self._config

    def effective(self) -> dict[str, EffectiveSetting]:
        return dict(self._effective)

    def is_stale(self) -> bool:
        return (
            self._stale or self._loaded_at is None or self._clock() - self._loaded_at >= self._ttl
        )

    async def snapshot(self) -> RuntimeConfig:
        """The config for a new turn: re-read first if the cache is stale."""

        if self.is_stale():
            await self.refresh()
        return self._config

    def invalidate(self) -> None:
        self._stale = True

    async def refresh(self) -> RuntimeConfig:
        """
        Re-read the table. On any failure the last-known-good values stay
        in effect and a warning is logged.
        """

        async with self._refresh_lock:
            try:
                async with self._session_factory() as session:
                    rows = await SystemSettingRepository(session=session).list_all()
            except Exception as exc:
                log.warning(
                    "Runtime settings could not be read; serving the last-known-good values.",
                    extra={
                        "operation": "runtime_settings_refresh",
                        "error_type": type(exc).__name__,
                    },
                )
                # Try again on the next turn, not on every call before then.
                self._loaded_at = self._clock()
                self._stale = False
                return self._config

            db_values = {row.key: row.value for row in rows}
            effective = resolve(settings=self._settings, db_values=db_values, locked=self._locked)
            by_key = {row.key: row for row in rows}
            effective = {
                key: (_with_row(setting, by_key[key]) if key in by_key else setting)
                for key, setting in effective.items()
            }
            try:
                validate_combination(self._values(effective), settings=self._settings)
            except SettingValidationError as exc:
                # Rows written around the admin API (SQL) that don't combine:
                # keep what we had rather than run a broken mode.
                log.error(
                    "Stored runtime settings are inconsistent; keeping the previous values.",
                    extra={
                        "operation": "runtime_settings_refresh",
                        "reason": error_text(exc),
                        "key": exc.key,
                    },
                )
                self._loaded_at = self._clock()
                self._stale = False
                return self._config

            old = self._config
            self._effective = effective
            self._config = to_runtime_config(self._values(effective))
            self._loaded_at = self._clock()
            self._stale = False

        if self._config != old:
            log.info(
                "Runtime settings changed.",
                extra={
                    "operation": "runtime_settings_refresh",
                    "rag_enabled": self._config.rag_enabled,
                    "routing_provider": self._config.routing_provider,
                    "sources": {key: s.source for key, s in effective.items() if s.source == "db"},
                },
            )
            for listener in self._listeners:
                result = listener(old, self._config)
                if asyncio.iscoroutine(result):
                    await result
        return self._config

    # -- multi-worker sync ---------------------------------------------------

    async def _listen(self) -> None:
        import asyncpg  # only on Postgres deployments

        assert self._listen_dsn is not None
        while True:
            connection = None
            try:
                connection = await asyncpg.connect(self._listen_dsn)
                await connection.add_listener(SETTINGS_CHANNEL, self._on_notify)
                for channel, callback in self._notify_callbacks.items():
                    await connection.add_listener(channel, _forward_to(callback))
                log.info(
                    "Listening for runtime settings changes.",
                    extra={"channels": [SETTINGS_CHANNEL, *self._notify_callbacks]},
                )
                # A change made while the connection was down is caught by the TTL.
                self.invalidate()
                for callback in self._notify_callbacks.values():
                    callback(None)
                while not connection.is_closed():
                    await asyncio.sleep(_LISTEN_RETRY_SECONDS)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning(
                    "Runtime settings listener disconnected; relying on the TTL until it reconnects.",
                    extra={
                        "operation": "runtime_settings_listen",
                        "error_type": type(exc).__name__,
                    },
                )
            finally:
                if connection is not None:
                    with contextlib.suppress(Exception):
                        await connection.close()
            await asyncio.sleep(_LISTEN_RETRY_SECONDS)

    def _on_notify(self, _connection: Any, _pid: int, _channel: str, key: str) -> None:
        log.info("Runtime setting change notified.", extra={"key": key})
        self.invalidate()

    @staticmethod
    def _values(effective: dict[str, EffectiveSetting]) -> dict[str, Any]:
        return {key: setting.value for key, setting in effective.items()}


def _forward_to(callback: NotifyCallback) -> Callable[[Any, int, str, str], None]:
    def listener(_connection: Any, _pid: int, _channel: str, payload: str) -> None:
        callback(payload)

    return listener


def _with_row(setting: EffectiveSetting, row: Any) -> EffectiveSetting:
    return EffectiveSetting(
        spec=setting.spec,
        value=setting.value,
        source=setting.source,
        locked=setting.locked,
        version=row.version,
        updated_by=row.updated_by,
        updated_at=row.updated_at,
        bootstrap_value=setting.bootstrap_value,
    )


def listen_dsn_for(settings: Settings) -> str | None:
    """asyncpg DSN for LISTEN, from the app's SQLAlchemy URL (Postgres only)."""

    url = settings.async_database_url
    if not url.startswith("postgresql"):
        return None
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)
