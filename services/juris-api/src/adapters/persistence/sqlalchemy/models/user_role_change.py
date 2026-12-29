"""
user_role_changes: the audit of changes to users.role. One row per change: whose
role, from what to what, who made it, why and when.

Written in the same transaction as the change (UserRoleService), which only the
operator commands use (wiring/cli/user_roles.py).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from adapters.persistence.sqlalchemy.base import Base
from adapters.persistence.sqlalchemy.mixins import PrimaryKeyMixin
from core.utils.datetime import utcnow


class UserRoleChange(Base, PrimaryKeyMixin):
    __tablename__ = "user_role_changes"
    _id_prefix = "urch"

    # SET NULL, not CASCADE: the audit outlives the user it names.
    user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    old_role: Mapped[str] = mapped_column(String(32), nullable=False)
    new_role: Mapped[str] = mapped_column(String(32), nullable=False)
    # The operator, as named by the command: not an application user.
    changed_by: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )
