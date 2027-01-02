"""
Step 1: who is calling.

Tokens come from juris-api: ES256, at most five minutes long, checked against
the keys it publishes (JWKS). The token is dropped here; later steps see only
the Principal.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

import httpx2
import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from mcp.server.auth.provider import AccessToken

from mcp_gateway.pipeline.context import Approval, Principal

logger = logging.getLogger(__name__)

ALGORITHM = "ES256"
MAX_TOKEN_LIFETIME_S = 300
# Clock difference tolerated between the two services.
_LEEWAY_S = 5
_REQUIRED_CLAIMS = ["iss", "aud", "exp", "iat", "sub", "jti", "role", "agent", "policy_version"]
# Must be text, and not empty.
_NAMING_CLAIMS = ("sub", "jti", "role", "agent", "policy_version")
# In a token for a write: the approval it is for. Its parts, all of them text.
_APPROVAL_CLAIM = "approval"
_APPROVAL_FIELDS = {"id", "server", "tool", "arguments_hash"}
# For a server that is called with the user's own connection.
_ACCOUNT_FIELDS = {"connection", "account"}
_MAX_APPROVAL_ID = 80
# After a failed fetch, wait this long before asking again.
_FAILURE_BACKOFF_S = 2.0


class JwksUnavailableError(Exception):
    """No usable key and the JWKS can't be fetched: neither valid nor invalid."""


class JwksCache:
    """
    juris-api's public signing keys by ``kid``.

    A key not seen before triggers a refetch, at most one per
    ``min_refetch_s``, so made-up kids can't be used to flood juris-api. If
    juris-api is down, keys already fetched stay usable for ``max_stale_s``.
    """

    def __init__(
        self,
        *,
        url: str,
        http_client: httpx2.AsyncClient,
        ttl_s: float,
        max_stale_s: float,
        min_refetch_s: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._url = url
        self._http_client = http_client
        self._ttl_s = ttl_s
        self._max_stale_s = max(ttl_s, max_stale_s)
        self._min_refetch_s = min_refetch_s
        self._clock = clock
        self._keys: dict[str, ec.EllipticCurvePublicKey] = {}
        self._fetched_at: float | None = None
        self._failed_at: float | None = None
        self._lock = asyncio.Lock()

    async def key(self, kid: str) -> ec.EllipticCurvePublicKey | None:
        """The key, None if juris-api doesn't publish it, or JwksUnavailableError."""

        if self._age() >= self._ttl_s or kid not in self._keys:
            async with self._lock:
                # Checked again: another request may have fetched meanwhile.
                if self._should_fetch(kid):
                    await self._fetch()

        if kid in self._keys and self._age() < self._max_stale_s:
            return self._keys[kid]
        if self._failed_at is not None or self._age() >= self._max_stale_s:
            raise JwksUnavailableError
        return None

    def _age(self) -> float:
        return float("inf") if self._fetched_at is None else self._clock() - self._fetched_at

    def _should_fetch(self, kid: str) -> bool:
        if self._failed_at is not None and self._clock() - self._failed_at < _FAILURE_BACKOFF_S:
            return False
        if self._age() >= self._ttl_s:
            return True
        return kid not in self._keys and self._age() >= self._min_refetch_s

    async def _fetch(self) -> None:
        try:
            response = await self._http_client.get(self._url)
            response.raise_for_status()
            keys = _signing_keys(response.json())
        except Exception as exc:
            self._failed_at = self._clock()
            logger.warning(
                "JWKS fetch failed.", extra={"fields": {"error_type": type(exc).__name__}}
            )
            return

        self._keys = keys
        self._fetched_at = self._clock()
        self._failed_at = None


def _signing_keys(document: Any) -> dict[str, ec.EllipticCurvePublicKey]:
    """Only P-256 signing keys with a kid; anything else is skipped."""

    keys: dict[str, ec.EllipticCurvePublicKey] = {}
    for item in document["keys"]:
        if (
            item.get("kty") != "EC"
            or item.get("crv") != "P-256"
            or item.get("use", "sig") != "sig"
            or item.get("alg", ALGORITHM) != ALGORITHM
            or not item.get("kid")
        ):
            continue
        key = jwt.PyJWK(item, algorithm=ALGORITHM).key
        if isinstance(key, ec.EllipticCurvePublicKey):
            keys[item["kid"]] = key
    return keys


class JwtAuthenticator:
    """Implements the SDK's TokenVerifier."""

    def __init__(
        self, *, keys: JwksCache, issuer: str, audience: str, names_agent: bool = True
    ) -> None:
        """``names_agent``: False for tokens of a person, not of a tool call."""

        unneeded = () if names_agent else ("agent",)
        self._required = [name for name in _REQUIRED_CLAIMS if name not in unneeded]
        self._naming = [name for name in _NAMING_CLAIMS if name not in unneeded]
        self._keys = keys
        self._issuer = issuer
        self._audience = audience

    async def verify_token(self, token: str) -> AccessToken | None:
        """
        None for an invalid token (401). Raises JwksUnavailableError when
        the signature can't be checked at all (503).
        """

        try:
            # Unverified, to pick the key. The algorithm is fixed here and
            # in decode(), never taken from the token.
            header = jwt.get_unverified_header(token)
            kid = header.get("kid")
            if header.get("alg") != ALGORITHM or not isinstance(kid, str) or not kid:
                return None

            key = await self._keys.key(kid)
            if key is None:
                return None

            claims = jwt.decode(
                token,
                key,
                algorithms=[ALGORITHM],
                issuer=self._issuer,
                audience=self._audience,
                leeway=_LEEWAY_S,
                options={"require": self._required},
            )
        except (jwt.InvalidTokenError, ValueError):
            return None

        if claims["exp"] - claims["iat"] > MAX_TOKEN_LIFETIME_S:
            return None
        if any(not isinstance(claims[name], str) or not claims[name] for name in self._naming):
            return None
        approval = claims.get(_APPROVAL_CLAIM)
        if approval is not None and not _is_approval(approval):
            return None

        return AccessToken(
            # The id, not the token: nothing after this step can leak it.
            token=claims["jti"],
            client_id=claims["iss"],
            scopes=[],
            subject=claims["sub"],
            claims={
                **{name: claims[name] for name in ("iss", *self._naming)},
                _APPROVAL_CLAIM: approval,
            },
        )


def _is_approval(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and value.keys() in (_APPROVAL_FIELDS, _APPROVAL_FIELDS | _ACCOUNT_FIELDS)
        and all(isinstance(part, str) and part for part in value.values())
        and len(value["id"]) <= _MAX_APPROVAL_ID
    )


def principal_from(token: AccessToken) -> Principal:
    claims = token.claims or {}
    approval = claims.get(_APPROVAL_CLAIM)
    return Principal(
        user_id=claims["sub"],
        role=claims["role"],
        agent=claims["agent"],
        issuer=claims["iss"],
        token_id=claims["jti"],
        approval=Approval(**approval) if approval is not None else None,
    )


def policy_version_of(token: AccessToken) -> str:
    """The version of the access policy the caller decided with."""

    version = (token.claims or {})["policy_version"]
    assert isinstance(version, str)  # checked in verify_token()
    return version
