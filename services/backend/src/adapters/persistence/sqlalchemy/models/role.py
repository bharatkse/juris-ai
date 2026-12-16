"""
User role and permission persistence models.

The source of truth for what each user role may do (application/
authorization/rbac/roles.py, DatabaseRolePermissionProvider):

    users.role --(name)--> roles --(role_id)--> role_permission_grants

A permission is one ActionTypeEnum value (read, analyze, generate, send,
manage_settings, ...), defined in code: there is no permission catalog
table. What a role grants is its role_permission_grants rows, so a grant
is a data change, not a deploy -- the same approach as agent_policies for
agent tool access.

role_permission_grants.permission is a plain string with no CHECK: values
are checked against ActionTypeEnum when written (RoleRepository), and a
stored value the enum no longer has is logged and ignored when read, so a
check still fails closed instead of erroring. A new enum value needs no
migration.

users.role deliberately has no foreign key to roles: a user whose role
has no row (or a disabled one) simply has no permissions, which is the
fail-closed outcome, and the column can be added to existing users before
the default roles are seeded at startup (wiring/factories/roles.py).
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
