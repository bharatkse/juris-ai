"""
JWT token utilities.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from adapters.persistence.sqlalchemy.models.user import User
from config.settings import get_settings

logger = logging.getLogger(__name__)


def create_access_token(
    user: User,
) -> tuple[str, int]:
    """
    Create an access token for a user.
    """

    settings = get_settings()

    expires_in = settings.security.access_token_expire_minutes * 60

    now = datetime.now(UTC)
    expires_at = now + timedelta(
        seconds=expires_in,
    )

    payload = {
        "sub": str(user.id),
        "email": user.email,
        "type": "access",
        "jti": uuid.uuid4().hex,
        "iat": now,
        "exp": expires_at,
    }

    try:
        token = jwt.encode(
            payload,
            settings.security.jwt_secret_key,
            algorithm=settings.security.JWT_ALGORITHM,
        )
    except Exception:
        logger.exception(
            "Failed to create access token user_id=%s",
            user.id,
        )
        raise

    logger.debug(
        "Access token created user_id=%s expires_in=%s",
        user.id,
        expires_in,
    )

    return token, expires_in


def create_refresh_token(
    *,
    user_id: str,
    jti: str,
    family_id: str,
    issued_at: datetime,
    expires_at: datetime,
) -> str:
    """
    Sign a refresh token for a stored ``refresh_tokens`` row.

    Deterministic for one row (same ``jti``, ``iat`` and ``exp``), so the
    reuse grace window can hand back the successor a parallel request
    already received.
    """

    settings = get_settings()

    payload = {
        "sub": str(user_id),
        "type": "refresh",
        "jti": jti,
        "fam": family_id,
        "iat": issued_at,
        "exp": expires_at,
    }

    try:
        return jwt.encode(
            payload,
            settings.security.jwt_secret_key,
            algorithm=settings.security.JWT_ALGORITHM,
        )
    except Exception:
        logger.exception(
            "Failed to create refresh token user_id=%s",
            user_id,
        )
        raise


def decode_token(
    token: str,
) -> dict[str, Any]:
    """
    Decode and validate a JWT token.

    Raises:
        jwt.InvalidTokenError: If the token is invalid, expired, malformed,
            or cannot be decoded.
        RuntimeError: If an unexpected JWT infrastructure error occurs.
    """

    settings = get_settings()

    try:
        payload = jwt.decode(
            token,
            settings.security.jwt_secret_key,
            algorithms=[settings.security.JWT_ALGORITHM],
            # Expiry decides. A host whose clock runs slightly behind the
            # issuer's must not refuse a token that was just issued.
            options={"verify_iat": False},
        )
    except jwt.InvalidTokenError:
        logger.warning(
            "JWT validation failed",
        )
        raise
    except Exception:
        logger.exception(
            "Unexpected error while decoding JWT",
        )
        raise

    logger.debug(
        "JWT decoded successfully",
    )

    return payload


def is_token_type(
    payload: dict[str, Any],
    token_type: str,
) -> bool:
    """
    Check whether a JWT has the expected token type.
    """

    actual_type = payload.get("type")

    if actual_type != token_type:
        logger.warning(
            "Invalid JWT token type expected=%s actual=%s",
            token_type,
            actual_type,
        )

        return False

    return True


def get_claim(
    payload: dict[str, Any],
    name: str,
) -> str | None:
    """
    Return a non-empty string claim, or None.
    """

    value = payload.get(name)

    if not value:
        return None

    return str(value)


def get_subject(
    payload: dict[str, Any],
) -> str | None:
    """
    Return the token subject.
    """

    subject = payload.get("sub")

    if not subject:
        logger.warning(
            "JWT subject is missing",
        )

        return None

    return str(subject)
