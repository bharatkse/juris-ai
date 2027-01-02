"""
Says who started connecting Gmail, and in which browser.

Google sends the browser back with a POST from its own site, which doesn't carry
the session cookie. The web app therefore keeps this token in a cookie of its
own, for that one address and a few minutes. It opens nothing else: an access
token has no audience, and this one is refused where none is expected.
"""

from __future__ import annotations

import time

import jwt

from config.settings import get_settings

_AUDIENCE = "gmail-sign-in"
# As long as the gateway keeps the sign-in.
TTL_S = 600


def issue_flow(*, user_id: str, browser: str) -> str:
    security = get_settings().security
    now = int(time.time())
    return jwt.encode(
        {"aud": _AUDIENCE, "sub": user_id, "browser": browser, "iat": now, "exp": now + TTL_S},
        security.jwt_secret_key,
        algorithm=security.JWT_ALGORITHM,
    )


def read_flow(token: str) -> tuple[str, str] | None:
    """The user's ID and the browser's secret. None: not ours, or too old."""

    security = get_settings().security
    try:
        claims = jwt.decode(
            token,
            security.jwt_secret_key,
            algorithms=[security.JWT_ALGORITHM],
            audience=_AUDIENCE,
            options={"require": ["aud", "sub", "browser", "exp"]},
        )
    except jwt.PyJWTError:
        return None
    return str(claims["sub"]), str(claims["browser"])
