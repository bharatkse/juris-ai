"""
Authentication service.

Login issues an access JWT and a refresh JWT. Refresh tokens are stored by
``jti`` (``refresh_tokens``) and rotate on every use: the old one is marked
used and replaced by a successor in the same family (one family per login).

- A rotated token presented again within ``REFRESH_TOKEN_REUSE_GRACE_SECONDS``
  re-issues the same successor pair (parallel requests from one browser).
- Later, it is reuse: the whole family is revoked and the call fails.
- Logout revokes the presented refresh token.

This service owns its own commit, like ``UserService``.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from jwt import InvalidTokenError
from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.models.refresh_token import RefreshToken
from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.repositories.refresh_token import (
    RefreshTokenRepository,
)
from adapters.persistence.sqlalchemy.repositories.user import UserRepository
from adapters.security.jwt import (
    create_access_token,
    create_refresh_token,
    decode_token,
    get_claim,
    get_subject,
    is_token_type,
)
from adapters.security.password import PasswordService
from application.services.base import BaseService
from config.settings import get_settings
from core.constants import REFRESH_TOKEN_REUSE_GRACE_SECONDS

logger = logging.getLogger(__name__)

_INVALID_REFRESH_TOKEN = "Invalid refresh token"


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _new_jti() -> str:
    return f"{RefreshToken._id_prefix}_{uuid.uuid4().hex}"


@dataclass(frozen=True, slots=True)
class TokenPair:
    """An access token and the refresh token issued with it."""

    access_token: str
    expires_in: int
    refresh_token: str
    refresh_expires_in: int


@dataclass(frozen=True, slots=True)
class _RefreshClaims:
    user_id: str
    jti: str


class AuthenticationService(BaseService):
    """
    Application service for authentication operations.
    """

    def __init__(
        self,
        *,
        session: AsyncSession,
        user_repository: UserRepository,
        password_service: PasswordService,
        refresh_token_repository: RefreshTokenRepository,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        super().__init__(session)
        self._user_repository = user_repository
        self._password_service = password_service
        self._refresh_tokens = refresh_token_repository
        self._clock = clock

    async def authenticate(
        self,
        *,
        email: str,
        password: str,
    ) -> User:
        """
        Authenticate a user using email and password.
        """

        logger.debug(
            "Authenticating user email=%s",
            email,
        )

        user = await self._user_repository.get_by_email(
            email,
        )

        if user is None:
            logger.warning(
                "Authentication failed: user not found email=%s",
                email,
            )

            raise ValueError(
                "Invalid email or password",
            )

        try:
            password_valid = self._password_service.verify(
                password,
                user.password_hash,
            )
        except Exception:
            logger.exception(
                "Password verification failed unexpectedly user_id=%s",
                user.id,
            )

            raise ValueError(
                "Unable to authenticate user",
            ) from None

        if not password_valid:
            logger.warning(
                "Authentication failed: invalid password user_id=%s",
                user.id,
            )

            raise ValueError(
                "Invalid email or password",
            )

        if not user.is_active:
            logger.warning(
                "Authentication denied: inactive user user_id=%s",
                user.id,
            )

            raise PermissionError(
                "User account is inactive",
            )

        logger.info(
            "User authenticated successfully user_id=%s",
            user.id,
        )

        return user

    async def issue_tokens(
        self,
        *,
        user: User,
    ) -> TokenPair:
        """
        Start a new token family for an authenticated user (login).
        """

        now = self._clock()
        row = self._new_row(
            user_id=str(user.id),
            family_id=uuid.uuid4().hex,
            now=now,
        )

        try:
            await self._refresh_tokens.create(row)
            pair = self._pair_for(user=user, row=row, now=now)
            await self.commit()
        except Exception:
            await self.rollback()
            logger.exception(
                "Failed to issue tokens user_id=%s",
                user.id,
            )
            raise

        logger.debug(
            "Tokens issued user_id=%s family_id=%s",
            user.id,
            row.family_id,
        )

        return pair

    async def rotate_refresh_token(
        self,
        *,
        refresh_token: str,
    ) -> TokenPair:
        """
        Exchange a refresh token for a new access + refresh pair.

        Raises:
            ValueError: the token is invalid, expired, revoked, of the wrong
                type, or reused after the grace window (which also revokes
                its family), or its user is unavailable.
        """

        claims = self._refresh_claims(refresh_token)
        now = self._clock()

        try:
            pair = await self._rotate(claims=claims, now=now)
        except _RefreshRejected as rejected:
            if rejected.revoke_family is not None:
                await self._revoke_family(rejected.revoke_family, now=now)
            else:
                await self.rollback()
            raise ValueError(str(rejected)) from None
        except Exception:
            await self.rollback()
            raise

        return pair

    async def revoke_refresh_token(
        self,
        *,
        refresh_token: str,
        user_id: str,
    ) -> bool:
        """
        Revoke the caller's refresh token (logout). A token that is invalid,
        expired or not the caller's is ignored: logout always succeeds.
        """

        try:
            claims = self._refresh_claims(refresh_token)
        except ValueError:
            return False

        if claims.user_id != str(user_id):
            logger.warning(
                "Logout presented another user's refresh token user_id=%s",
                user_id,
            )
            return False

        try:
            revoked = await self._refresh_tokens.revoke(
                jti=claims.jti,
                user_id=claims.user_id,
                now=self._clock(),
            )
            await self.commit()
        except Exception:
            await self.rollback()
            raise

        logger.info(
            "Refresh token revoked on logout user_id=%s revoked=%s",
            user_id,
            revoked,
        )

        return revoked

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------

    @staticmethod
    def _refresh_claims(
        refresh_token: str,
    ) -> _RefreshClaims:
        try:
            payload = decode_token(refresh_token)
        except InvalidTokenError:
            logger.warning(
                "Refresh failed: invalid or expired refresh token",
            )
            raise ValueError(_INVALID_REFRESH_TOKEN) from None

        if not is_token_type(payload, "refresh"):
            logger.warning(
                "Refresh failed: invalid token type",
            )
            raise ValueError("Invalid token type")

        user_id = get_subject(payload)
        jti = get_claim(payload, "jti")

        if not user_id or not jti:
            logger.warning(
                "Refresh failed: subject or jti missing",
            )
            raise ValueError(_INVALID_REFRESH_TOKEN)

        return _RefreshClaims(user_id=user_id, jti=jti)

    async def _rotate(
        self,
        *,
        claims: _RefreshClaims,
        now: datetime,
    ) -> TokenPair:
        user = await self._user_repository.get(claims.user_id)

        if user is None or not user.is_active:
            logger.warning(
                "Refresh denied: user unavailable user_id=%s",
                claims.user_id,
            )
            raise _RefreshRejected("User is not available")

        await self._refresh_tokens.delete_expired_for_user(
            user_id=claims.user_id,
            now=now,
        )

        successor_jti = _new_jti()
        rotated = await self._refresh_tokens.mark_rotated(
            jti=claims.jti,
            user_id=claims.user_id,
            successor_jti=successor_jti,
            now=now,
        )

        if rotated is not None:
            successor = self._new_row(
                user_id=claims.user_id,
                family_id=rotated.family_id,
                now=now,
                jti=successor_jti,
            )
            await self._refresh_tokens.create(successor)
            pair = self._pair_for(user=user, row=successor, now=now)
            await self.commit()

            logger.info(
                "Refresh token rotated user_id=%s family_id=%s",
                user.id,
                rotated.family_id,
            )
            return pair

        return await self._reissue_within_grace(
            user=user,
            claims=claims,
            now=now,
        )

    async def _reissue_within_grace(
        self,
        *,
        user: User,
        claims: _RefreshClaims,
        now: datetime,
    ) -> TokenPair:
        """
        The token could not be rotated: it is unknown, expired, revoked or
        already used. Only a recent rotation is forgiven.
        """

        row = await self._refresh_tokens.get(claims.jti)

        if row is None or row.user_id != claims.user_id:
            logger.warning(
                "Refresh failed: unknown refresh token user_id=%s",
                claims.user_id,
            )
            raise _RefreshRejected(_INVALID_REFRESH_TOKEN)

        if row.revoked_at is not None:
            logger.warning(
                "Refresh failed: revoked refresh token presented " "user_id=%s family_id=%s",
                claims.user_id,
                row.family_id,
            )
            raise _RefreshRejected(
                _INVALID_REFRESH_TOKEN,
                revoke_family=row.family_id,
            )

        if row.used_at is None:
            # Not used and not revoked, so it is expired.
            raise _RefreshRejected(_INVALID_REFRESH_TOKEN)

        grace = timedelta(seconds=REFRESH_TOKEN_REUSE_GRACE_SECONDS)
        within_grace = now - row.used_at <= grace

        successor = (
            await self._refresh_tokens.get(row.replaced_by)
            if within_grace and row.replaced_by
            else None
        )

        if successor is None or successor.revoked_at is not None or successor.expires_at <= now:
            if within_grace and successor is not None:
                raise _RefreshRejected(_INVALID_REFRESH_TOKEN)

            logger.warning(
                "Refresh token reuse detected; revoking family " "user_id=%s family_id=%s",
                claims.user_id,
                row.family_id,
            )
            raise _RefreshRejected(
                "Refresh token reuse detected",
                revoke_family=row.family_id,
            )

        pair = self._pair_for(user=user, row=successor, now=now)
        # Commits the opportunistic expired-row delete.
        await self.commit()

        logger.info(
            "Rotated refresh token re-presented within grace; "
            "re-issued successor user_id=%s family_id=%s",
            user.id,
            row.family_id,
        )
        return pair

    async def _revoke_family(
        self,
        family_id: str,
        *,
        now: datetime,
    ) -> None:
        try:
            # Drop anything half-done in this transaction, then revoke in a
            # fresh one: the revocation must commit even though the call fails.
            await self.rollback()
            count = await self._refresh_tokens.revoke_family(
                family_id=family_id,
                now=now,
            )
            await self.commit()
        except Exception:
            await self.rollback()
            logger.exception(
                "Failed to revoke refresh token family family_id=%s",
                family_id,
            )
            raise

        logger.warning(
            "Refresh token family revoked family_id=%s tokens=%s",
            family_id,
            count,
        )

    @staticmethod
    def _new_row(
        *,
        user_id: str,
        family_id: str,
        now: datetime,
        jti: str | None = None,
    ) -> RefreshToken:
        ttl = get_settings().security.REFRESH_TOKEN_TTL
        return RefreshToken(
            id=jti or _new_jti(),
            user_id=user_id,
            family_id=family_id,
            expires_at=now + timedelta(seconds=ttl),
            created_at=now,
            updated_at=now,
        )

    @staticmethod
    def _pair_for(
        *,
        user: User,
        row: RefreshToken,
        now: datetime,
    ) -> TokenPair:
        access_token, expires_in = create_access_token(user)
        refresh_token = create_refresh_token(
            user_id=row.user_id,
            jti=row.id,
            family_id=row.family_id,
            issued_at=row.created_at,
            expires_at=row.expires_at,
        )
        return TokenPair(
            access_token=access_token,
            expires_in=expires_in,
            refresh_token=refresh_token,
            refresh_expires_in=max(
                1,
                int((row.expires_at - now).total_seconds()),
            ),
        )


class _RefreshRejected(Exception):
    """Internal: a refresh that must fail, optionally revoking a family."""

    def __init__(
        self,
        message: str,
        *,
        revoke_family: str | None = None,
    ) -> None:
        super().__init__(message)
        self.revoke_family = revoke_family
