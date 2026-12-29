"""
Runtime settings persistence (config/runtime_settings.py).

One row per registry key that an admin has set; a key with no row uses
its env/code default, so an empty table is the deployment's bootstrap
behaviour. Read only by RuntimeSettingsService (wiring/runtime_settings.py);
written only by the admin settings service, which also appends the audit
row in the same transaction.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from adapters.persistence.sqlalchemy.base import Base
from adapters.persistence.sqlalchemy.mixins import PrimaryKeyMixin
from core.utils.datetime import utcnow

# JSONB on Postgres; plain JSON where unit tests run (SQLite).
JSON_VALUE = JSON().with_variant(JSONB(), "postgresql")


class SystemSetting(Base):
    """
    A runtime setting's stored value. Keyed by the registry key, not a
    generated id (so no PrimaryKeyMixin). ``version`` increments on every
    write; a write names the version it read (optimistic locking).
    """

    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Any] = mapped_column(JSON_VALUE, nullable=True)
    value_type: Mapped[str] = mapped_column(String(16), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_secret: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
    updated_by: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")


class SystemSettingAudit(Base, PrimaryKeyMixin):
    """
    One row per settings write (set or reset). Secret values are stored
    masked (config.runtime_settings.mask), never in clear.
    """

    __tablename__ = "system_settings_audit"
    _id_prefix = "ssau"

    key: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    old_value: Mapped[Any] = mapped_column(JSON_VALUE, nullable=True)
    new_value: Mapped[Any] = mapped_column(JSON_VALUE, nullable=True)
    changed_by: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
