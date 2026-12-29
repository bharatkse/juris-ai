"""
Provider API key cryptography. Both keys are derived from the app secret
(JWT_SECRET_KEY) with HKDF-SHA256, each with its own fixed salt and info, so
nothing else derived from or signed with that secret can coincide with them,
and every worker derives the same keys with nothing stored.

- StorageCipher: encryption at rest (llm_provider_settings). AES-256-GCM, a
  fresh random 96-bit nonce per write, the provider name as associated data:
  a ciphertext copied to another provider's row fails authentication.
  A changed app secret makes every stored key unreadable
  (CredentialCipherError): the provider shows key_invalid until the key is
  entered again.
- TransportKey and open_transport_credential(): the key as the browser sends
  it, ECIES on P-256 ("ECDH-ES+A256GCM"): the browser makes an ephemeral P-256
  key pair, runs ECDH with the server's static public key, derives an AES-256
  key with HKDF-SHA256 (TRANSPORT_CONTENT_SALT / _INFO) and encrypts the JSON
  {"provider", "api_key", "iat"} with AES-GCM, the kid as associated data.
  The server's static private scalar is derived from the app secret.
  Decrypted only to be sealed again for storage, within one request.

Nothing here logs, and no error carries key material or plaintext.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from pydantic import SecretStr

from core.credentials import TRANSPORT_MAX_AGE_SECONDS, TRANSPORT_MAX_SKEW_SECONDS
from core.exceptions.credentials import CredentialTransportKeyError, LLMCredentialValueError

NONCE_BYTES = 12
AES_KEY_BYTES = 32

# Derivations from the app secret: a fixed salt and info per purpose.
STORAGE_SALT = b"juris-ai/llm-api-key"
STORAGE_INFO = b"juris-ai/llm-api-key/v1"
TRANSPORT_SALT = b"juris-ai/llm-api-key-transport"
TRANSPORT_INFO = b"juris-ai/llm-api-key-transport/v1"
# The browser's content key: HKDF over the ECDH shared secret.
TRANSPORT_CONTENT_SALT = b"juris-ai/llm-api-key-transport/content"
TRANSPORT_CONTENT_INFO = b"juris-ai/llm-api-key-transport/v1/a256gcm"

TRANSPORT_ALGORITHM = "ECDH-ES+A256GCM"
API_KEY_MIN_CHARS = 8
API_KEY_MAX_CHARS = 256
_P256_ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_COORDINATE_BYTES = 32


def _hkdf(secret: bytes, *, salt: bytes, info: bytes, length: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(secret)


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(value: Any) -> bytes:
    if not isinstance(value, str):
        raise CredentialTransportKeyError(reason="malformed")
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (binascii.Error, ValueError):
        raise CredentialTransportKeyError(reason="malformed") from None


class CredentialCipherError(Exception):
    """A sealed credential can't be opened. Carries no detail by design."""


@dataclass(frozen=True, slots=True)
class SealedCredential:
    ciphertext: bytes
    nonce: bytes

    def __repr__(self) -> str:
        return "SealedCredential()"


class StorageCipher:
    def __init__(self, *, app_secret: SecretStr) -> None:
        self._cipher = AESGCM(
            _hkdf(
                app_secret.get_secret_value().encode("utf-8"),
                salt=STORAGE_SALT,
                info=STORAGE_INFO,
                length=AES_KEY_BYTES,
            )
        )

    def encrypt(self, provider: str, plaintext: bytes) -> SealedCredential:
        nonce = os.urandom(NONCE_BYTES)
        return SealedCredential(
            ciphertext=self._cipher.encrypt(nonce, plaintext, provider.encode()), nonce=nonce
        )

    def decrypt(self, provider: str, sealed: SealedCredential) -> bytes:
        """The plaintext, or CredentialCipherError (another secret, tampered, another provider)."""

        if len(sealed.nonce) != NONCE_BYTES:
            raise CredentialCipherError()
        try:
            return self._cipher.decrypt(sealed.nonce, sealed.ciphertext, provider.encode())
        except InvalidTag:
            raise CredentialCipherError() from None

    def __repr__(self) -> str:
        return "StorageCipher()"


# -- transport (browser -> server) --------------------------------------------


@dataclass(frozen=True, slots=True)
class TransportEnvelope:
    """What the browser sends: all binary fields base64url."""

    kid: str
    epk_jwk: dict[str, Any]
    iv: str
    ciphertext: str


class TransportKey:
    """The server's static P-256 key, derived from the app secret."""

    def __init__(self, *, app_secret: SecretStr) -> None:
        okm = _hkdf(
            app_secret.get_secret_value().encode("utf-8"),
            salt=TRANSPORT_SALT,
            info=TRANSPORT_INFO,
            length=48,  # 128 bits over the order: the reduction's bias is negligible
        )
        scalar = int.from_bytes(okm, "big") % (_P256_ORDER - 1) + 1
        self._private = ec.derive_private_key(scalar, ec.SECP256R1())
        numbers = self._private.public_key().public_numbers()
        self._x = numbers.x.to_bytes(_COORDINATE_BYTES, "big")
        self._y = numbers.y.to_bytes(_COORDINATE_BYTES, "big")
        self._kid = hashlib.sha256(b"\x04" + self._x + self._y).hexdigest()[:16]

    @property
    def kid(self) -> str:
        return self._kid

    def public_jwk(self) -> dict[str, Any]:
        """The public key as a JWK, for crypto.subtle.importKey("jwk", ..., ECDH)."""

        return {
            "kty": "EC",
            "crv": "P-256",
            "x": _b64url(self._x),
            "y": _b64url(self._y),
            "kid": self._kid,
            "alg": TRANSPORT_ALGORITHM,
            "use": "enc",
        }

    def decrypt(self, envelope: TransportEnvelope) -> bytes:
        if envelope.kid != self._kid:
            raise CredentialTransportKeyError(reason="unknown_kid")
        epk = _ephemeral_key(envelope.epk_jwk)
        iv = _b64url_decode(envelope.iv)
        ciphertext = _b64url_decode(envelope.ciphertext)
        if len(iv) != NONCE_BYTES:
            raise CredentialTransportKeyError(reason="malformed")
        shared = self._private.exchange(ec.ECDH(), epk)
        key = _hkdf(
            shared, salt=TRANSPORT_CONTENT_SALT, info=TRANSPORT_CONTENT_INFO, length=AES_KEY_BYTES
        )
        try:
            return AESGCM(key).decrypt(iv, ciphertext, self._kid.encode())
        except InvalidTag:
            raise CredentialTransportKeyError(reason="undecryptable") from None

    def __repr__(self) -> str:
        return f"TransportKey(kid={self._kid!r})"


def _ephemeral_key(jwk: Any) -> ec.EllipticCurvePublicKey:
    """The browser's ephemeral public key; a point not on P-256 is refused."""

    if not isinstance(jwk, dict) or jwk.get("kty") != "EC" or jwk.get("crv") != "P-256":
        raise CredentialTransportKeyError(reason="malformed")
    x = _b64url_decode(jwk.get("x"))
    y = _b64url_decode(jwk.get("y"))
    if len(x) != _COORDINATE_BYTES or len(y) != _COORDINATE_BYTES:
        raise CredentialTransportKeyError(reason="malformed")
    try:
        return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b"\x04" + x + y)
    except ValueError:
        raise CredentialTransportKeyError(reason="malformed") from None


def _valid_api_key(value: Any) -> bool:
    return (
        isinstance(value, str)
        and API_KEY_MIN_CHARS <= len(value) <= API_KEY_MAX_CHARS
        and all("!" <= char <= "~" for char in value)
    )


def open_transport_credential(
    key: TransportKey,
    *,
    envelope: TransportEnvelope,
    provider: str,
    now: float,
) -> SecretStr:
    """
    The API key from a browser-sealed payload, checked against its intent:
    the provider the request names, and ``iat`` within
    TRANSPORT_MAX_AGE_SECONDS of ``now`` (Unix seconds). Raises
    CredentialTransportKeyError (422) for the transport, and
    LLMCredentialValueError (422) for a key that can't be one. The caller
    seals the result for storage at once and keeps it nowhere.
    """

    plaintext = key.decrypt(envelope)
    try:
        payload = json.loads(plaintext)
    except (UnicodeDecodeError, ValueError):
        raise CredentialTransportKeyError(reason="malformed") from None
    if not isinstance(payload, dict) or set(payload) != {"provider", "api_key", "iat"}:
        raise CredentialTransportKeyError(reason="malformed")
    iat = payload["iat"]
    if isinstance(iat, bool) or not isinstance(iat, int | float):
        raise CredentialTransportKeyError(reason="malformed")
    if payload["provider"] != provider:
        raise CredentialTransportKeyError(reason="wrong_provider")
    if not now - TRANSPORT_MAX_AGE_SECONDS <= iat <= now + TRANSPORT_MAX_SKEW_SECONDS:
        raise CredentialTransportKeyError(reason="expired")
    if not _valid_api_key(payload["api_key"]):
        raise LLMCredentialValueError()
    return SecretStr(payload["api_key"])
