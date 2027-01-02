"""
User role and permission persistence models.

NOT USED any more: packages/authz/src/juris_authz/policy.yaml replaced it. The
rows are kept as they were for `make authz-compare`; a later migration drops
the table, and this file with it.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from adapters.persistence.sqlalchemy.base import Base
from adapters.persistence.sqlalchemy.mixins import PrimaryKeyMixin, TimestampMixin
from core.utils.datetime import utcnow


class RolePermissionGrant(Base):
    """One permission (an ActionTypeEnum value) a role grants."""

    __tablename__ = "role_permission_grants"

    role_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("roles.id", ondelete="CASCADE"),
        primary_key=True,
    )

    permission: Mapped[str] = mapped_column(
        String(32),
        primary_key=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
    )


class RoleModel(
    Base,
    PrimaryKeyMixin,
    TimestampMixin,
):
    """
    One user role. Its grants govern both RBAC checks: which capabilities
    a user may request (before planning) and which concrete actions they
    may take, plus manage_settings.
    """

    __tablename__ = "roles"
    _id_prefix = "role"

    name: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        unique=True,
        index=True,
    )

    enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="true",
    )

    # selectin: a role is always read together with its grants.
    grants: Mapped[list[RolePermissionGrant]] = relationship(
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by=RolePermissionGrant.permission,
    )

    @property
    def permission_names(self) -> list[str]:
        return [grant.permission for grant in self.grants]
