"""
A CredentialStore for client tests: fixed shared keys in memory, counting
reads. ``invalid``: providers whose stored key can't be opened (key_invalid).
seal_for_transport(): a key as the browser sends it.
"""

from __future__ import annotations

import base64
import json
import os
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from pydantic import SecretStr

from adapters.security.credential_crypto import (
    TRANSPORT_CONTENT_INFO,
    TRANSPORT_CONTENT_SALT,
    TransportEnvelope,
    TransportKey,
)
from core.credentials import KeySourceEnum, ProviderKeyStatus, ResolvedApiKey
from core.exceptions.credentials import CredentialDecryptError, LLMCredentialMissingError
from core.llm_models import KeyStatusEnum


class StaticCredentialStore:
    def __init__(
        self,
        keys: dict[str, str] | None = None,
        *,
        invalid: set[str] | None = None,
    ) -> None:
        self.keys = dict(keys or {})
        self.invalid = set(invalid or ())
        self.reads = 0

    async def get_api_key(self, provider: str) -> ResolvedApiKey:
        self.reads += 1
        if provider in self.invalid:
            raise CredentialDecryptError(provider=provider)
        if provider not in self.keys:
            raise LLMCredentialMissingError(provider=provider)
        return ResolvedApiKey(key=SecretStr(self.keys[provider]), source=KeySourceEnum.GLOBAL)

    async def key_status(self, provider: str) -> ProviderKeyStatus:
        if provider in self.invalid:
            status = KeyStatusEnum.INVALID
        elif provider in self.keys:
            status = KeyStatusEnum.READY
        else:
            status = KeyStatusEnum.NONE
        return ProviderKeyStatus(
            provider=provider,
            key_status=status,
            fingerprint=self.keys[provider][-4:] if provider in self.keys else None,
        )

    def has_env_key(self, provider: str) -> bool:
        return False

    def invalidate(self, payload: str | None = None) -> None:
        return None


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def seal_for_transport(
    key: TransportKey,
    *,
    provider: str,
    api_key: str,
    iat: float,
    payload: Any = None,
    kid: str | None = None,
) -> TransportEnvelope:
    """What the browser sends, made here with the same scheme."""

    jwk = key.public_jwk()
    server = ec.EllipticCurvePublicKey.from_encoded_point(
        ec.SECP256R1(),
        b"\x04"
        + base64.urlsafe_b64decode(jwk["x"] + "==")
        + base64.urlsafe_b64decode(jwk["y"] + "=="),
    )
    ephemeral = ec.generate_private_key(ec.SECP256R1())
    aes = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=TRANSPORT_CONTENT_SALT,
        info=TRANSPORT_CONTENT_INFO,
    ).derive(ephemeral.exchange(ec.ECDH(), server))
    body = (
        payload if payload is not None else {"provider": provider, "api_key": api_key, "iat": iat}
    )
    iv = os.urandom(12)
    ciphertext = AESGCM(aes).encrypt(iv, json.dumps(body).encode(), (kid or key.kid).encode())
    numbers = ephemeral.public_key().public_numbers()
    return TransportEnvelope(
        kid=kid or key.kid,
        epk_jwk={
            "kty": "EC",
            "crv": "P-256",
            "x": _b64url(numbers.x.to_bytes(32, "big")),
            "y": _b64url(numbers.y.to_bytes(32, "big")),
        },
        iv=_b64url(iv),
        ciphertext=_b64url(ciphertext),
    )
