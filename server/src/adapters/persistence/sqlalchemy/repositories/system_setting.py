"""
System settings repository (runtime settings, config/runtime_settings.py).

Never commits: the admin settings service owns the transaction and
writes the value, the audit row and the change notification together.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.exc import IntegrityError

from adapters.persistence.sqlalchemy.models.system_setting import (
    SystemSetting,
    SystemSettingAudit,
)
from adapters.persistence.sqlalchemy.repositories.base import BaseRepository

# Postgres channel every API worker listens on (wiring/runtime_settings.py).
SETTINGS_CHANNEL = "system_settings_changed"


class SystemSettingRepository(BaseRepository[SystemSetting]):
    _model = SystemSetting

    async def list_all(self) -> list[SystemSetting]:
        result = await self._session.execute(select(SystemSetting))
        return list(result.scalars().all())

    async def get(self, *, key: str) -> SystemSetting | None:
        return await self._session.get(SystemSetting, key)

    async def write(
        self,
        *,
        key: str,
        value: Any,
        value_type: str,
        description: str,
        is_secret: bool,
        expected_version: int,
        updated_by: str | None,
    ) -> int | None:
        """
        Store ``value`` if the row is still at ``expected_version`` (0: no
        row yet). Returns the new version, or None when the version is stale.
        """

        if expected_version == 0:
            try:
                async with self._session.begin_nested():
                    await self._session.execute(
                        insert(SystemSetting).values(
                            key=key,
                            value=value,
                            value_type=value_type,
                            description=description,
                            is_secret=is_secret,
                            updated_by=updated_by,
                            version=1,
                        )
                    )
            except IntegrityError:
                return None
            return 1

        result = await self._session.execute(
            update(SystemSetting)
            .where(SystemSetting.key == key, SystemSetting.version == expected_version)
            .values(value=value, updated_by=updated_by, version=SystemSetting.version + 1)
            .returning(SystemSetting.version)
        )
        return result.scalar_one_or_none()

    async def remove(self, *, key: str, expected_version: int) -> bool:
        """Delete the row if still at ``expected_version``; False when stale."""

        result = await self._session.execute(
            delete(SystemSetting)
            .where(SystemSetting.key == key, SystemSetting.version == expected_version)
            .returning(SystemSetting.key)
        )
        return result.scalar_one_or_none() is not None

    async def add_audit(
        self,
        *,
        key: str,
        old_value: Any,
        new_value: Any,
        changed_by: str | None,
        request_id: str | None,
    ) -> None:
        self._session.add(
            SystemSettingAudit(
                key=key,
                old_value=old_value,
                new_value=new_value,
                changed_by=changed_by,
                request_id=request_id,
            )
        )
        await self.flush()

    async def list_audit(
        self, *, key: str | None = None, limit: int = 50
    ) -> list[SystemSettingAudit]:
        query = select(SystemSettingAudit).order_by(SystemSettingAudit.changed_at.desc())
        if key is not None:
            query = query.where(SystemSettingAudit.key == key)
        result = await self._session.execute(query.limit(limit))
        return list(result.scalars().all())

    async def notify_changed(self, *, key: str) -> None:
        """
        Tell every worker the key changed. Postgres delivers it on commit,
        and not at all if the transaction rolls back. A no-op elsewhere
        (SQLite in unit tests).
        """

        if self._session.bind.dialect.name != "postgresql":
            return
        await self._session.execute(
            text("SELECT pg_notify(:channel, :key)"),
            {"channel": SETTINGS_CHANNEL, "key": key},
        )
