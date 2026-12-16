"""
StorageCipher and the key derivations (adapters/security/credential_crypto.py):
AES-256-GCM at rest under a key derived from the app secret with HKDF, the
provider as associated data. The same secret derives the same keys in any
process; another secret opens nothing.
"""

from __future__ import annotations

import subprocess
import sys

import pytest
from pydantic import SecretStr

from adapters.security.credential_crypto import (
    NONCE_BYTES,
    CredentialCipherError,
    SealedCredential,
    StorageCipher,
    TransportKey,
)

SECRET = SecretStr("unit-test-app-secret-0123456789")


def _cipher(secret: SecretStr = SECRET) -> StorageCipher:
    return StorageCipher(app_secret=secret)


def test_a_sealed_key_opens_for_its_provider() -> None:
    sealed = _cipher().encrypt("groq", b"gsk_0123456789abcdef")

    assert _cipher().decrypt("groq", sealed) == b"gsk_0123456789abcdef"
    assert len(sealed.nonce) == NONCE_BYTES
    assert b"0123456789abcdef" not in sealed.ciphertext


def test_every_seal_has_a_fresh_nonce() -> None:
    first = _cipher().encrypt("groq", b"same-key-value")
    second = _cipher().encrypt("groq", b"same-key-value")

    assert first.nonce != second.nonce
    assert first.ciphertext != second.ciphertext


def test_a_ciphertext_moved_to_another_provider_does_not_open() -> None:
    sealed = _cipher().encrypt("groq", b"gsk_0123456789abcdef")

    with pytest.raises(CredentialCipherError):
        _cipher().decrypt("xai", sealed)


def test_a_changed_app_secret_opens_nothing() -> None:
    sealed = _cipher().encrypt("groq", b"gsk_0123456789abcdef")

    with pytest.raises(CredentialCipherError):
        _cipher(SecretStr("another-app-secret-0123456789")).decrypt("groq", sealed)


def test_a_tampered_ciphertext_does_not_open() -> None:
    sealed = _cipher().encrypt("groq", b"gsk_0123456789abcdef")
    flipped = bytes([sealed.ciphertext[0] ^ 1]) + sealed.ciphertext[1:]

    with pytest.raises(CredentialCipherError):
        _cipher().decrypt("groq", SealedCredential(ciphertext=flipped, nonce=sealed.nonce))


def test_nothing_secret_is_in_a_repr() -> None:
    sealed = _cipher().encrypt("groq", b"gsk_0123456789abcdef")

    assert repr(sealed) == "SealedCredential()"
    assert repr(_cipher()) == "StorageCipher()"
    assert "unit-test-app-secret" not in repr(TransportKey(app_secret=SECRET))


_OTHER_PROCESS = """
import sys
sys.path.insert(0, "src")
from pydantic import SecretStr
from adapters.security.credential_crypto import StorageCipher, TransportKey, SealedCredential
secret = SecretStr(sys.argv[1])
nonce, ciphertext = bytes.fromhex(sys.argv[2]), bytes.fromhex(sys.argv[3])
print(StorageCipher(app_secret=secret).decrypt("groq", SealedCredential(ciphertext, nonce)).decode())
print(TransportKey(app_secret=secret).kid)
"""


def test_the_derived_keys_are_the_same_in_another_process() -> None:
    sealed = _cipher().encrypt("groq", b"gsk_0123456789abcdef")

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            _OTHER_PROCESS,
            SECRET.get_secret_value(),
            sealed.nonce.hex(),
            sealed.ciphertext.hex(),
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    opened, kid = result.stdout.split()
    assert opened == "gsk_0123456789abcdef"
    assert kid == TransportKey(app_secret=SECRET).kid
