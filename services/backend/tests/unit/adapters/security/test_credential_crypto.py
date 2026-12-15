"""
StorageCipher (adapters/security/credential_crypto.py): AES-256-GCM with
the provider as associated data and a versioned master key.
"""

from __future__ import annotations

import os
from dataclasses import replace

import pytest

from adapters.security.credential_crypto import (
    CredentialCipherError,
    SealedCredential,
    StorageCipher,
)

KEY_V1 = os.urandom(32)
KEY_V2 = os.urandom(32)
API_KEY = b"xai-0123456789abcdefWXYZ"


def _cipher(version: int = 1) -> StorageCipher:
    return StorageCipher(keys={1: KEY_V1, 2: KEY_V2}, current_version=version)


def test_a_sealed_key_opens_for_its_own_provider() -> None:
    sealed = _cipher().encrypt("xai", API_KEY)

    assert _cipher().decrypt("xai", sealed) == API_KEY
    assert sealed.key_version == 1
    assert API_KEY not in sealed.ciphertext


def test_every_write_gets_a_fresh_nonce() -> None:
    first, second = _cipher().encrypt("xai", API_KEY), _cipher().encrypt("xai", API_KEY)

    assert first.nonce != second.nonce
    assert first.ciphertext != second.ciphertext
    assert len(first.nonce) == 12


def test_a_tampered_ciphertext_does_not_open() -> None:
    sealed = _cipher().encrypt("xai", API_KEY)
    flipped = bytes([sealed.ciphertext[0] ^ 1]) + sealed.ciphertext[1:]

    with pytest.raises(CredentialCipherError):
        _cipher().decrypt("xai", replace(sealed, ciphertext=flipped))


def test_a_ciphertext_moved_to_another_provider_does_not_open() -> None:
    sealed = _cipher().encrypt("xai", API_KEY)

    with pytest.raises(CredentialCipherError):
        _cipher().decrypt("groq", sealed)


def test_a_key_version_that_is_not_configured_does_not_open() -> None:
    sealed = _cipher(version=2).encrypt("xai", API_KEY)
    only_v1 = StorageCipher(keys={1: KEY_V1}, current_version=1)

    with pytest.raises(CredentialCipherError):
        only_v1.decrypt("xai", sealed)


def test_the_wrong_key_under_the_right_version_does_not_open() -> None:
    sealed = _cipher().encrypt("xai", API_KEY)
    other_v1 = StorageCipher(keys={1: os.urandom(32)}, current_version=1)

    with pytest.raises(CredentialCipherError):
        other_v1.decrypt("xai", sealed)


def test_a_previous_version_still_opens_after_the_current_one_moves_on() -> None:
    sealed_v1 = _cipher(version=1).encrypt("groq", API_KEY)

    assert _cipher(version=2).decrypt("groq", sealed_v1) == API_KEY


def test_errors_and_reprs_carry_no_key_material() -> None:
    cipher = _cipher()
    sealed = cipher.encrypt("xai", API_KEY)

    with pytest.raises(CredentialCipherError) as caught:
        cipher.decrypt("groq", sealed)

    for text in (str(caught.value), repr(caught.value), repr(cipher), repr(sealed)):
        assert API_KEY.decode() not in text
        assert sealed.ciphertext.hex() not in text
        assert KEY_V1.hex() not in text


def test_the_current_version_must_have_a_key() -> None:
    with pytest.raises(ValueError):
        StorageCipher(keys={1: KEY_V1}, current_version=2)


def test_master_keys_must_be_32_bytes() -> None:
    with pytest.raises(ValueError):
        StorageCipher(keys={1: b"short"}, current_version=1)


def test_a_malformed_nonce_does_not_open() -> None:
    sealed = _cipher().encrypt("xai", API_KEY)

    with pytest.raises(CredentialCipherError):
        _cipher().decrypt("xai", SealedCredential(sealed.ciphertext, b"\x00" * 8, 1))
