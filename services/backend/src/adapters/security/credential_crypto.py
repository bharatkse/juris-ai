"""
Encryption at rest for provider API keys (llm_provider_credentials).

AES-256-GCM under a versioned master key (LLM_CREDENTIALS_MASTER_KEY,
config/security.py), a fresh random 96-bit nonce per write, and the
provider name as associated data: a ciphertext copied onto another
provider's row fails authentication instead of decrypting.

Nothing here logs, and no error carries key material or plaintext.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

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

    def encrypt(self, provider: str, plaintext: bytes) -> SealedCredential:
        nonce = os.urandom(NONCE_BYTES)
        ciphertext = self._ciphers[self._current_version].encrypt(
            nonce, plaintext, provider.encode()
        )
        return SealedCredential(
            ciphertext=ciphertext, nonce=nonce, key_version=self._current_version
        )

    def decrypt(self, provider: str, sealed: SealedCredential) -> bytes:
        """
        The plaintext, or CredentialCipherError when the key version isn't
        configured or authentication fails (tampered, wrong provider).
        """

        cipher = self._ciphers.get(sealed.key_version)
        if cipher is None or len(sealed.nonce) != NONCE_BYTES:
            raise CredentialCipherError()
        try:
            return cipher.decrypt(sealed.nonce, sealed.ciphertext, provider.encode())
        except InvalidTag:
            raise CredentialCipherError() from None

    def __repr__(self) -> str:
        return f"StorageCipher(current_version={self._current_version}, versions={sorted(self._ciphers)})"
