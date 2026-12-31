"""
Keyed hashes (HMAC-SHA256).

A plain hash of a short or guessable text (an email address, "yes") can be
turned back into it by hashing guesses. A keyed one can't without the key,
and still finds equal values.

arguments_hash() is the exception, a plain one: for comparing within one
request, never for storing or logging.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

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


def arguments_hash(arguments: Mapping[str, Any]) -> str:
    """
    The same for equal JSON objects, whatever the order of their keys. Both
    services compute it: an approval holds for these arguments only.
    """

    text = json.dumps(
        arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return hashlib.sha256(text.encode()).hexdigest()


def _digest(key: bytes, fields: dict[str, Value]) -> bytes:
    return hmac.new(key, canonical(fields), hashlib.sha256).digest()
