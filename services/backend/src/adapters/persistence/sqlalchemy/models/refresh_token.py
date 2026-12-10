"""
Refresh-token persistence model.

One row per issued refresh JWT. The row ``id`` is the token's ``jti``
claim. Rows are what make rotation and reuse detection possible: a JWT
alone is stateless.

- ``family_id`` groups every token descended from one login. Reuse of a
  rotated token past the grace window revokes the whole family.
- ``used_at`` + ``replaced_by`` record a rotation. Within the grace window
  the old ``jti`` re-issues the pair for ``replaced_by`` instead of
  counting as reuse (parallel requests from one browser).
- ``revoked_at`` is set by logout, reuse detection, password change or
  deactivation.

See application/services/auth.py for the rotation logic.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from adapters.persistence.sqlalchemy.base import Base
from adapters.persistence.sqlalchemy.mixins import PrimaryKeyMixin, TimestampMixin


class RefreshToken(
    Base,
    PrimaryKeyMixin,
    TimestampMixin,
):
    """One issued refresh token (``id`` == JWT ``jti``) and its rotation state."""

    __tablename__ = "refresh_tokens"
    _id_prefix = "rtok"

    user_id: Mapped[str] = mapped_column(
        ForeignKey(
            "users.id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )

    family_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
    )

    replaced_by: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
    )

    used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
