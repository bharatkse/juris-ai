"""
Refresh-token repository.

Every state change is one conditional UPDATE, so two requests racing on
the same token can't both rotate it: Postgres re-checks the WHERE clause
after the row lock, and the loser sees no row. Never commits; the
caller (AuthenticationService) owns the transaction.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, select, update

from adapters.persistence.sqlalchemy.models.refresh_token import RefreshToken
from adapters.persistence.sqlalchemy.repositories.base import BaseRepository


class RefreshTokenRepository(
    BaseRepository[RefreshToken],
):
    """Persistence for issued refresh tokens (row ``id`` == JWT ``jti``)."""

    _model = RefreshToken

    async def create(
        self,
        token: RefreshToken,
    ) -> RefreshToken:
        """Persist a newly issued refresh token."""

        return await self.persist(
            token,
        )

    async def get(
        self,
        jti: str,
    ) -> RefreshToken | None:
        """Return the token row for ``jti``, or None."""

        result = await self._session.execute(
            select(self._model).where(self._model.id == jti),
        )

        return result.scalar_one_or_none()

    async def mark_rotated(
        self,
        *,
        jti: str,
        user_id: str,
        successor_jti: str,
        now: datetime,
    ) -> RefreshToken | None:
        """
        Mark an unused, unrevoked, unexpired token as rotated to
        ``successor_jti``. Returns the row when this call won, else None.
        """

        result = await self._session.execute(
            update(self._model)
            .where(
                self._model.id == jti,
                self._model.user_id == user_id,
                self._model.used_at.is_(None),
                self._model.revoked_at.is_(None),
                self._model.expires_at > now,
            )
            .values(
                used_at=now,
                replaced_by=successor_jti,
                updated_at=now,
            )
            .returning(self._model)
            .execution_options(synchronize_session=False),
        )

        return result.scalar_one_or_none()

    async def revoke(
        self,
        *,
        jti: str,
        user_id: str,
        now: datetime,
    ) -> bool:
        """Revoke one of the user's tokens. True if a row changed."""

        result = await self._session.execute(
            update(self._model)
            .where(
                self._model.id == jti,
                self._model.user_id == user_id,
                self._model.revoked_at.is_(None),
            )
            .values(revoked_at=now, updated_at=now)
            .returning(self._model.id)
            .execution_options(synchronize_session=False),
        )

        return result.first() is not None

    async def revoke_family(
        self,
        *,
        family_id: str,
        now: datetime,
    ) -> int:
        """Revoke every live token of one login's family. Returns the count."""

        result = await self._session.execute(
            update(self._model)
            .where(
                self._model.family_id == family_id,
                self._model.revoked_at.is_(None),
            )
            .values(revoked_at=now, updated_at=now)
            .returning(self._model.id)
            .execution_options(synchronize_session=False),
        )

        return len(result.all())

    async def delete_expired_for_user(
        self,
        *,
        user_id: str,
        now: datetime,
    ) -> int:
        """Delete the user's expired rows. Returns the count."""

        result = await self._session.execute(
            delete(self._model)
            .where(
                self._model.user_id == user_id,
                self._model.expires_at <= now,
            )
            .returning(self._model.id)
            .execution_options(synchronize_session=False),
        )

        return len(result.all())
