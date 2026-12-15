"""
Provider API key cryptography.

- StorageCipher: encryption at rest (llm_provider_credentials). AES-256-GCM
  under a versioned master key (LLM_CREDENTIALS_MASTER_KEY,
  config/security.py), a fresh random 96-bit nonce per write, and the
  row's scope "<owner or global>:<provider>" as associated data: a
  ciphertext copied to another user, to the global row or to another
  provider fails authentication instead of decrypting.
- TransportKeyring and open_transport_credential(): the key as the admin UI
  sends it, encrypted in the browser with RSA-OAEP (SHA-256) to the
  transport key (CREDENTIAL_TRANSPORT_PRIVATE_KEY, by kid), as the JSON
  {"provider", "api_key", "iat"}. Decrypted only to be sealed again for
  storage, within one request.

Nothing here logs, and no error carries key material or plaintext.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr

from core.credentials import TRANSPORT_MAX_AGE_SECONDS, TRANSPORT_MAX_SKEW_SECONDS
from core.exceptions.credentials import CredentialTransportKeyError, LLMCredentialValueError

NONCE_BYTES = 12
MASTER_KEY_BYTES = 32


class CredentialCipherError(Exception):
    """A sealed credential can't be opened. Carries no detail by design."""


@dataclass(frozen=True, slots=True)
class SealedCredential:
    ciphertext: bytes
    nonce: bytes
    key_version: int

    def __repr__(self) -> str:
        return f"SealedCredential(key_version={self.key_version})"


class StorageCipher:
    def __init__(self, *, keys: Mapping[int, bytes], current_version: int) -> None:
        if current_version not in keys:
            raise ValueError("The current master key version has no key.")
        if any(len(key) != MASTER_KEY_BYTES for key in keys.values()):
            raise ValueError("Master keys must be 32 bytes.")
        self._ciphers = {version: AESGCM(key) for version, key in keys.items()}
        self._current_version = current_version

    @property
    def current_version(self) -> int:
        return self._current_version

    @property
    def versions(self) -> frozenset[int]:
        return frozenset(self._ciphers)

    def encrypt(self, scope: str, plaintext: bytes) -> SealedCredential:
        """Seal for one row; ``scope`` is its credential_scope(owner, provider)."""

        nonce = os.urandom(NONCE_BYTES)
        ciphertext = self._ciphers[self._current_version].encrypt(nonce, plaintext, scope.encode())
        return SealedCredential(
            ciphertext=ciphertext, nonce=nonce, key_version=self._current_version
        )

    def decrypt(self, scope: str, sealed: SealedCredential) -> bytes:
        """
        The plaintext, or CredentialCipherError when the key version isn't
        configured or authentication fails (tampered, another row's scope).
        """

        cipher = self._ciphers.get(sealed.key_version)
        if cipher is None or len(sealed.nonce) != NONCE_BYTES:
            raise CredentialCipherError()
        try:
            return cipher.decrypt(sealed.nonce, sealed.ciphertext, scope.encode())
        except InvalidTag:
            raise CredentialCipherError() from None

    def __repr__(self) -> str:
        return f"StorageCipher(current_version={self._current_version}, versions={sorted(self._ciphers)})"


# -- transport (browser -> server) --------------------------------------------

TRANSPORT_ALGORITHM = "RSA-OAEP-256"
MIN_TRANSPORT_KEY_BITS = 3072
API_KEY_MIN_CHARS = 8
API_KEY_MAX_CHARS = 256
_OAEP = padding.OAEP(
    mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None
)


def _b64url_uint(value: int) -> str:
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _load_private_key(pem: str) -> rsa.RSAPrivateKey:
    """An RSA private key of at least MIN_TRANSPORT_KEY_BITS, or ValueError (no key text)."""

    try:
        key = serialization.load_pem_private_key(pem.encode("utf-8"), password=None)
    except (ValueError, TypeError):
        raise ValueError("is not an unencrypted PEM private key.") from None
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ValueError("must be an RSA key.")
    if key.key_size < MIN_TRANSPORT_KEY_BITS:
        raise ValueError(f"must be at least {MIN_TRANSPORT_KEY_BITS} bits.")
    return key


class TransportKeyring:
    """
    The transport private keys by kid: the current one, whose public half
    the browser is given, and a previous one still accepted after a
    rotation. Any other kid is refused.
    """

    def __init__(self, *, keys: Mapping[str, str], current_kid: str) -> None:
        if current_kid not in keys:
            raise ValueError("The current transport kid has no key.")
        loaded: dict[str, rsa.RSAPrivateKey] = {}
        for kid, pem in keys.items():
            try:
                loaded[kid] = _load_private_key(pem)
            except ValueError as exc:
                raise ValueError(f"Credential transport key {kid!r} {exc}") from None
        self._keys = loaded
        self._current_kid = current_kid

    @property
    def current_kid(self) -> str:
        return self._current_kid

    def public_jwk(self) -> dict[str, Any]:
        """The current key's public half as a JWK, for crypto.subtle.importKey."""

        numbers = self._keys[self._current_kid].public_key().public_numbers()
        return {
            "kty": "RSA",
            "kid": self._current_kid,
            "alg": TRANSPORT_ALGORITHM,
            "use": "enc",
            "key_ops": ["encrypt"],
            "n": _b64url_uint(numbers.n),
            "e": _b64url_uint(numbers.e),
        }

    def decrypt(self, kid: str, ciphertext: bytes) -> bytes:
        key = self._keys.get(kid)
        if key is None:
            raise CredentialTransportKeyError(reason="unknown_kid")
        try:
            return key.decrypt(ciphertext, _OAEP)
        except ValueError:
            raise CredentialTransportKeyError(reason="undecryptable") from None

    def __repr__(self) -> str:
        return f"TransportKeyring(current_kid={self._current_kid!r}, kids={sorted(self._keys)})"


def _valid_api_key(value: Any) -> bool:
    return (
        isinstance(value, str)
        and API_KEY_MIN_CHARS <= len(value) <= API_KEY_MAX_CHARS
        and all("!" <= char <= "~" for char in value)
    )


def open_transport_credential(
    keyring: TransportKeyring,
    *,
    kid: str,
    ciphertext_b64: str,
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

    try:
        ciphertext = base64.b64decode(ciphertext_b64, validate=True)
    except (binascii.Error, ValueError):
        raise CredentialTransportKeyError(reason="malformed") from None
    plaintext = keyring.decrypt(kid, ciphertext)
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
