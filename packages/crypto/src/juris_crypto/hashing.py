"""
Keyed hashes (HMAC-SHA256).

A plain hash of a short or guessable text (an email address, "yes") can be
turned back into it by hashing guesses. A keyed one can't without the key,
and still finds equal values.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass

from juris_crypto.encoding import Value, canonical
from juris_crypto.keyring import KeyRing


@dataclass(frozen=True, slots=True)
class KeyedHash:
    key_id: str
    digest: bytes


def keyed_hash(ring: KeyRing, **fields: Value) -> KeyedHash:
    """With the active key. `fields` name what is hashed, so that uses can't be mixed up."""

    return KeyedHash(key_id=ring.active_id, digest=_digest(ring.active, fields))


def keyed_hashes(ring: KeyRing, **fields: Value) -> list[KeyedHash]:
    """With every loaded key: what to search for while a rotation is under way."""

    return [KeyedHash(key_id=key_id, digest=_digest(key, fields)) for key_id, key in ring]


def _digest(key: bytes, fields: dict[str, Value]) -> bytes:
    return hmac.new(key, canonical(fields), hashlib.sha256).digest()
