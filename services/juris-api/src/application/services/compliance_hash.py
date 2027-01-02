"""
The hash that stands for a text in the compliance log.

HMAC over the text's SHA-256. A plain SHA-256 of a short or guessable message
can be turned back into it by trying guesses, also after the message was
deleted for good; this one can't without the key. Hashing the SHA-256, not the
text, is what lets old plain hashes be converted
(compliance_hash_conversion.py).
"""

from __future__ import annotations

import hashlib

from juris_crypto import KeyRing, keyed_hash

# In the payload next to a keyed hash. A hash without it is an old, plain one.
KEY_ID_FIELD = "hash_key_id"


class ComplianceHasher:
    """``keys``: None when no key is configured. Hashes are then left out."""

    def __init__(self, keys: KeyRing | None) -> None:
        self._keys = keys

    def of_text(self, text: str, *, field: str) -> dict[str, str]:
        """What to add to a payload."""

        return self.of_sha256(hashlib.sha256(text.encode()).hexdigest(), field=field)

    def of_sha256(self, sha256: str, *, field: str) -> dict[str, str]:
        if self._keys is None:
            return {}
        found = keyed_hash(self._keys, use="compliance-log", sha256=bytes.fromhex(sha256))
        return {field: found.digest.hex(), KEY_ID_FIELD: found.key_id}
