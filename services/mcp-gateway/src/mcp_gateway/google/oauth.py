"""
Google's sign-in and token service. The only code that handles tokens, next
to the one that sends with them (client.py).

Nothing Google answers is logged or raised: an answer can hold a token.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeGuard
from urllib.parse import urlencode

import httpx2
import jwt

from mcp_gateway.google.settings import GoogleConfig

logger = logging.getLogger(__name__)

SEND = "gmail.send"
_SCOPES = ("openid", "email", "https://www.googleapis.com/auth/gmail.send")
# Google returns some permissions under another name than it was asked for.
_MEANING = {
    "openid": "openid",
    "email": "email",
    "https://www.googleapis.com/auth/userinfo.email": "email",
    "https://www.googleapis.com/auth/gmail.send": SEND,
}
_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
_LEEWAY_S = 30
# ASCII only: no look-alike letter and no wide "@".
PLAIN_ADDRESS = re.compile(
    r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+",
    re.ASCII,
)


class GoogleUnavailableError(Exception):
    """No usable answer. Says nothing about the connection: try again later."""


class ConnectionEndedError(Exception):
    """``invalid_grant``: this token is never accepted again."""


class SignInRefusedError(Exception):
    """Google's answer isn't one we accept."""


@dataclass(frozen=True, slots=True, repr=False)
class SignedIn:
    subject: str
    address: str
    # Without permission to send there is nothing to keep.
    may_send: bool
    # None if Google gave none.
    refresh_token: str | None
    access_token: str


class GoogleOAuth:
    def __init__(
        self,
        config: GoogleConfig,
        *,
        timeout_s: float,
        transport_factory: Callable[[], httpx2.AsyncBaseTransport],
    ) -> None:
        self._config = config
        self._timeout_s = timeout_s
        # With the egress guard.
        self._transport_factory = transport_factory

    def authorization_url(self, *, state: str, nonce: str, verifier: str) -> str:
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        query = {
            "client_id": self._config.client_id,
            "redirect_uri": self._config.redirect_uri,
            "response_type": "code",
            # In a POST body: in no address, history or access log.
            "response_mode": "form_post",
            "scope": " ".join(_SCOPES),
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge.decode().rstrip("="),
            "code_challenge_method": "S256",
            "access_type": "offline",
            "prompt": "consent select_account",
        }
        return f"{self._config.authorize_url}?{urlencode(query)}"

    async def exchange(self, *, code: str, verifier: str, nonce: str) -> SignedIn:
        """GoogleUnavailableError or SignInRefusedError."""

        status, answer = await self._post(
            self._config.token_url,
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self._config.redirect_uri,
                "code_verifier": verifier,
                **self._client(),
            },
        )
        if status != 200:
            raise self._error(status, answer, refused=SignInRefusedError)
        access, scope = answer.get("access_token"), answer.get("scope")
        refresh, identity = answer.get("refresh_token"), answer.get("id_token")
        if not (_text(access) and _text(identity) and isinstance(scope, str)):
            raise SignInRefusedError
        permissions = {_MEANING.get(name, "other") for name in scope.split()}
        if "other" in permissions:
            await self.revoke(access)
            raise SignInRefusedError
        try:
            claims = await self._identity(identity, nonce=nonce)
        except (GoogleUnavailableError, SignInRefusedError):
            await self.revoke(access)
            raise
        return SignedIn(
            subject=claims["sub"],
            address=claims["email"],
            may_send=SEND in permissions,
            refresh_token=refresh if _text(refresh) else None,
            access_token=access,
        )

    async def access_token(self, refresh_token: str) -> tuple[str, str | None]:
        """
        A new access token, and the new refresh token if Google replaced it.
        ConnectionEndedError only if Google says so; anything else is
        GoogleUnavailableError.
        """

        status, answer = await self._post(
            self._config.token_url,
            {"grant_type": "refresh_token", "refresh_token": refresh_token, **self._client()},
        )
        if status != 200:
            raise self._error(status, answer, refused=ConnectionEndedError)
        token, replaced = answer.get("access_token"), answer.get("refresh_token")
        if not _text(token):
            raise GoogleUnavailableError
        return token, replaced if _text(replaced) and replaced != refresh_token else None

    async def revoke(self, token: str) -> bool:
        """Whether Google has ended the connection. Never raises."""

        try:
            status, answer = await self._post(self._config.revoke_url, {"token": token})
        except GoogleUnavailableError:
            return False
        # An unknown token is one that has ended already.
        return status == 200 or (status == 400 and answer.get("error") == "invalid_token")

    def _client(self) -> dict[str, str]:
        return {
            "client_id": self._config.client_id,
            "client_secret": self._config.client_secret,
        }

    def _error(self, status: int, answer: dict[str, Any], *, refused: type[Exception]) -> Exception:
        code = answer.get("error")
        if code == "invalid_grant":
            return refused()
        # Google's documented codes only: anything else is its own text.
        known = code if code in _KNOWN_ERRORS else None
        log = logger.error if known in _OUR_FAULT else logger.warning
        log(
            "google_token_service_failed",
            extra={"fields": {"status": status, "error": known}},
        )
        return GoogleUnavailableError()

    async def _identity(self, token: str, *, nonce: str) -> dict[str, Any]:
        """The checked claims. Keys are fetched each time: connecting is rare."""

        try:
            async with self._http() as client:
                response = await client.get(self._config.keys_url)
                response.raise_for_status()
                published = jwt.PyJWKSet.from_dict(response.json())
        except Exception as exc:
            _log_failure("keys", exc)
            raise GoogleUnavailableError from None
        try:
            kid = jwt.get_unverified_header(token).get("kid")
            key = next(key for key in published.keys if key.key_id == kid)
            claims: dict[str, Any] = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self._config.client_id,
                issuer=_ISSUERS,
                leeway=_LEEWAY_S,
                options={"require": ["iss", "aud", "exp", "iat", "sub", "nonce", "email"]},
            )
        except (jwt.PyJWTError, StopIteration, ValueError):
            raise SignInRefusedError from None
        if (
            claims["nonce"] != nonce
            or claims.get("azp", self._config.client_id) != self._config.client_id
            or claims.get("email_verified") is not True
            or not _text(claims["sub"])
            or not isinstance(claims["email"], str)
            or not PLAIN_ADDRESS.fullmatch(claims["email"])
        ):
            raise SignInRefusedError
        return claims

    async def _post(self, url: str, fields: dict[str, str]) -> tuple[int, dict[str, Any]]:
        try:
            async with self._http() as client:
                response = await client.post(
                    url, data=fields, headers={"Accept": "application/json"}
                )
        except Exception as exc:
            _log_failure("post", exc)
            raise GoogleUnavailableError from None
        try:
            answer = response.json()
        except ValueError:
            answer = None
        return response.status_code, answer if isinstance(answer, dict) else {}

    def _http(self) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(
            transport=self._transport_factory(),
            timeout=self._timeout_s,
            follow_redirects=False,
            trust_env=False,
        )


# Our registration at Google is wrong: nobody can send until it is corrected.
_OUR_FAULT = frozenset({"invalid_client", "unauthorized_client", "redirect_uri_mismatch"})
_KNOWN_ERRORS = _OUR_FAULT | {"invalid_request", "invalid_scope", "temporarily_unavailable"}


def _text(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value)


def _log_failure(step: str, exc: Exception) -> None:
    logger.warning(
        "google_sign_in_unreachable",
        extra={"fields": {"step": step, "error_type": type(exc).__name__}},
    )
