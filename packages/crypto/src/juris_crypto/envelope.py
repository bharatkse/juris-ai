"""
Envelope encryption: AES-256-GCM with a new data key for every record, and
that data key wrapped by a key-encryption key (KEK).

- `context` names what the ciphertext belongs to (record ID, user, server,
  tool...). It isn't stored here; opening needs the same values, so a
  ciphertext moved to another record, or a record whose fields were changed,
  doesn't open.
- The wrapped key is separate from the ciphertext. Rotating a KEK rewraps
  data keys and leaves every ciphertext as it is; deleting the wrapped key
  makes its record unreadable for good, backups aside.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from juris_crypto.encoding import Value, bound
from juris_crypto.errors import DecryptionError
from juris_crypto.keyring import KEY_BYTES, KeyRing

VERSION = 1
_NONCE_BYTES = 12


@dataclass(frozen=True, slots=True, repr=False)
class WrappedKey:
    """A record's data key, readable only with the KEK `key_id`."""

    key_id: str
    wrapped: bytes


@dataclass(frozen=True, slots=True, repr=False)
class Sealed:
    ciphertext: bytes
    key: WrappedKey
    version: int = VERSION


def seal(plaintext: bytes, *, record_id: str, context: Mapping[str, Value], kek: KeyRing) -> Sealed:
    data_key = os.urandom(KEY_BYTES)
    return Sealed(
        ciphertext=_encrypt(data_key, plaintext, _content_aad(record_id, context, VERSION)),
        key=_wrap(data_key, record_id=record_id, kek=kek),
    )


def unseal(sealed: Sealed, *, record_id: str, context: Mapping[str, Value], kek: KeyRing) -> bytes:
    """Raises UnknownKeyError or DecryptionError; neither says more."""

    if sealed.version != VERSION:
        raise DecryptionError("The record was sealed in an unknown format.")
    data_key = _unwrap(sealed.key, record_id=record_id, kek=kek)
    return _decrypt(data_key, sealed.ciphertext, _content_aad(record_id, context, sealed.version))


def rewrap(key: WrappedKey, *, record_id: str, kek: KeyRing) -> WrappedKey:
    """The same data key under the active KEK. The ciphertext doesn't change."""

    return _wrap(_unwrap(key, record_id=record_id, kek=kek), record_id=record_id, kek=kek)


def check_key(key: WrappedKey, *, record_id: str, kek: KeyRing) -> None:
    """Raises unless the loaded KEK opens this record's data key."""

    _unwrap(key, record_id=record_id, kek=kek)


def _wrap(data_key: bytes, *, record_id: str, kek: KeyRing) -> WrappedKey:
    key_id = kek.active_id
    return WrappedKey(
        key_id=key_id, wrapped=_encrypt(kek.active, data_key, _key_aad(record_id, key_id))
    )


def _unwrap(key: WrappedKey, *, record_id: str, kek: KeyRing) -> bytes:
    return _decrypt(kek.get(key.key_id), key.wrapped, _key_aad(record_id, key.key_id))


def _content_aad(record_id: str, context: Mapping[str, Value], version: int) -> bytes:
    return bound(context, record_id=record_id, version=version, part="content")


def _key_aad(record_id: str, key_id: str) -> bytes:
    return bound({}, record_id=record_id, version=VERSION, part="key", key_id=key_id)


def _encrypt(key: bytes, plaintext: bytes, aad: bytes) -> bytes:
    nonce = os.urandom(_NONCE_BYTES)
    return nonce + AESGCM(key).encrypt(nonce, plaintext, aad)


def _decrypt(key: bytes, data: bytes, aad: bytes) -> bytes:
    try:
        return AESGCM(key).decrypt(data[:_NONCE_BYTES], data[_NONCE_BYTES:], aad)
    except (InvalidTag, ValueError):
        raise DecryptionError(
            "The record can't be opened: changed, moved or another key."
        ) from None
