"""
Key rings: the keys of one purpose, by ID, one of them active.

The text form, in a file or a variable, is one key per line:

    <key id> <base64 of 32 random bytes>

The first line is the active key, used for everything new. The others only
read what they wrote. Rotating is putting a new line on top; a line may be
removed once nothing uses its key any more.

There are no default keys: no key configured is an error for the caller to
raise, never a fallback.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import re
import secrets
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from types import MappingProxyType

from juris_crypto.errors import KeyConfigurationError, UnknownKeyError

KEY_BYTES = 32

# Goes into records and file names, so no separators.
_KEY_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
# 32 random bytes with fewer than 16 different values don't happen by
# chance; a typed or padded key looks like that.
_MIN_DISTINCT_BYTES = 16


class KeyRing:
    """The keys of one purpose. Never shows them: not in repr, not in errors."""

    def __init__(self, *, purpose: str, keys: Iterable[tuple[str, bytes]]) -> None:
        pairs = list(keys)
        if not pairs:
            raise KeyConfigurationError(f"No {purpose} key is configured.")
        for key_id, key in pairs:
            _check(purpose=purpose, key_id=key_id, key=key)
        by_id = dict(pairs)
        if len(by_id) != len(pairs):
            raise KeyConfigurationError(f"Two {purpose} keys have the same ID.")
        if len(set(by_id.values())) != len(pairs):
            raise KeyConfigurationError(f"Two {purpose} key IDs have the same key.")
        self.purpose = purpose
        self.active_id = pairs[0][0]
        self._keys: Mapping[str, bytes] = MappingProxyType(by_id)

    @property
    def active(self) -> bytes:
        return self._keys[self.active_id]

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(self._keys)

    def get(self, key_id: str) -> bytes:
        try:
            return self._keys[key_id]
        except KeyError:
            raise UnknownKeyError(purpose=self.purpose, key_id=key_id) from None

    def __contains__(self, key_id: object) -> bool:
        return key_id in self._keys

    def __iter__(self) -> Iterator[tuple[str, bytes]]:
        return iter(self._keys.items())

    def __repr__(self) -> str:
        return f"KeyRing(purpose={self.purpose!r}, active_id={self.active_id!r}, ids={self.ids!r})"


def _check(*, purpose: str, key_id: str, key: bytes) -> None:
    if not _KEY_ID.fullmatch(key_id):
        raise KeyConfigurationError(
            f"A {purpose} key ID is invalid: use lowercase letters, digits and dashes (32 at most)."
        )
    if len(key) != KEY_BYTES:
        raise KeyConfigurationError(f"The {purpose} key {key_id!r} is not {KEY_BYTES} bytes.")
    if len(set(key)) < _MIN_DISTINCT_BYTES:
        raise KeyConfigurationError(f"The {purpose} key {key_id!r} is not a random key.")


def parse_keyring(text: str, *, purpose: str) -> KeyRing:
    """Errors name the line, never its content: it may hold a key."""

    keys: list[tuple[str, bytes]] = []
    # ";" too, for an environment variable on one line.
    lines = [line.strip() for line in text.replace(";", "\n").splitlines()]
    for number, line in enumerate((line for line in lines if line), start=1):
        if line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 2:
            raise KeyConfigurationError(
                f"Line {number} of the {purpose} keys is not '<key id> <base64 key>'."
            )
        try:
            key = base64.b64decode(parts[1], validate=True)
        except (binascii.Error, ValueError):
            raise KeyConfigurationError(
                f"Line {number} of the {purpose} keys has no valid base64 key."
            ) from None
        keys.append((parts[0], key))
    return KeyRing(purpose=purpose, keys=keys)


def load_keyring(*, purpose: str, file: Path | None, value: str | None) -> KeyRing | None:
    """
    From the secret file, or else the value (an environment variable, for
    development). None when neither is given. A file that is named but can't
    be read is an error, never "not configured".
    """

    if file is not None and value:
        raise KeyConfigurationError(
            f"The {purpose} keys are given twice, as a file and as a variable; keep one."
        )
    if file is not None:
        try:
            text = file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise KeyConfigurationError(
                f"The {purpose} key file can't be read ({type(exc).__name__})."
            ) from None
        return parse_keyring(text, purpose=purpose)
    if value:
        return parse_keyring(value, purpose=purpose)
    return None


def require_distinct(*rings: KeyRing) -> None:
    """One key per purpose: whoever gets one must not get what another protects."""

    seen: list[tuple[str, bytes]] = []
    for ring in rings:
        for _, key in ring:
            for purpose, other in seen:
                if purpose != ring.purpose and hmac.compare_digest(key, other):
                    raise KeyConfigurationError(
                        f"The {ring.purpose} and {purpose} keys are the same; each needs its own."
                    )
            seen.append((ring.purpose, key))


def new_key_line(key_id: str) -> str:
    """A line for a key file, with a new random key."""

    if not _KEY_ID.fullmatch(key_id):
        raise KeyConfigurationError(
            "The key ID is invalid: use lowercase letters, digits and dashes (32 at most)."
        )
    return f"{key_id} {base64.b64encode(secrets.token_bytes(KEY_BYTES)).decode()}"
