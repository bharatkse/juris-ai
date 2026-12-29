"""
User ORM model.
"""

from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, Date, DateTime, String, false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from adapters.persistence.sqlalchemy.base import Base
from adapters.persistence.sqlalchemy.mixins import PrimaryKeyMixin, TimestampMixin
from core.constants import DEFAULT_USER_ROLE
from core.enums import GenderEnum

if TYPE_CHECKING:
    from .agent_action import AgentAction
    from .approval import Approval
    from .conversation import Conversation
    from .user_memory import UserMemory


class User(PrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "users"
    _id_prefix = "user"

    email: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        index=True,
        nullable=False,
    )
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    first_name: Mapped[str] = mapped_column(String(50), nullable=True)
    last_name: Mapped[str] = mapped_column(String(50), nullable=True)
    gender: Mapped[GenderEnum] = mapped_column(String(10), nullable=True)
    date_of_birth: Mapped[date] = mapped_column(Date, nullable=True)
    phone_number: Mapped[str] = mapped_column(String(20), nullable=True)
    is_active: Mapped[Boolean] = mapped_column(Boolean, default=True)

    # The user's role: a name the access policy knows (packages/authz), which
    # says what it allows; an unknown one allows nothing. Existing and new
    # users are "member". Changed only by the operator commands
    # (application/services/user_roles.py), never through the API.
    role: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=DEFAULT_USER_ROLE,
        server_default=DEFAULT_USER_ROLE,
    )

    # Opt-in consent to persisting durable facts across conversations
    # (see UserMemory). Default OFF: nothing is extracted or injected
    # until the user turns this on, and turning it off hard-deletes
    # everything stored (UserMemoryService.set_consent).
    memory_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )

    # When memory_enabled last changed either way, so consent given or
    # withdrawn is demonstrable. NULL until the user first touches it.
    memory_consent_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    conversations: Mapped[list["Conversation"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )

    # The database enforces ON DELETE CASCADE; passive_deletes stops the
    # ORM from trying to NULL a NOT NULL user_id first if a User is ever
    # deleted through the session.
    memories: Mapped[list["UserMemory"]] = relationship(
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    agent_actions: Mapped[list["AgentAction"]] = relationship(
        back_populates="user",
    )

    requested_approvals: Mapped[list["Approval"]] = relationship(
        foreign_keys="Approval.requested_by",
        back_populates="requester",
    )

    approved_approvals: Mapped[list["Approval"]] = relationship(
        foreign_keys="Approval.approved_by",
        back_populates="approver",
    )

    def __repr__(self) -> str:
        return f"User(" f"id={self.id!r}, " f"email={self.email!r}" f")"

    @property
    def full_name(self) -> str:
        return " ".join(filter(None, [self.first_name, self.last_name]))
