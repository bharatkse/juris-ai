"""
A chain of records: each one's MAC covers the record and the MAC before it.

Changing, removing, inserting or reordering a record breaks every check
from there on, for anyone without the chain key. Each record names the key
its MAC was made with, and that name is covered too, so the chain goes on
over a key change: the first record under the new key still covers the last
MAC made with the old one. The old chain key must stay loaded for as long
as its records are to be verified.

Two limits. Records missing at the end leave a valid, shorter chain: compare
its end with a head kept elsewhere. And whoever holds the chain key and can
write to the table can build a valid chain.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping

from juris_crypto.encoding import Value, bound
from juris_crypto.keyring import KeyRing

# What the first record's MAC covers instead of a previous one.
GENESIS = b"\x00" * 32


def chain_mac(
    ring: KeyRing, *, key_id: str, sequence: int, previous: bytes, fields: Mapping[str, Value]
) -> bytes:
    body = bound(fields, key_id=key_id, sequence=sequence, previous=previous)
    return hmac.new(ring.get(key_id), body, hashlib.sha256).digest()


def mac_matches(expected: bytes, actual: bytes) -> bool:
    return hmac.compare_digest(expected, actual)
