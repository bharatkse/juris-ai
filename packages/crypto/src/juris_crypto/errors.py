"""Errors. None of them ever carries key material, plaintext or ciphertext."""

from __future__ import annotations


class CryptoError(Exception):
    """Base class."""


class KeyConfigurationError(CryptoError):
    """A key is missing, malformed, or used for two purposes."""


class UnknownKeyError(CryptoError):
    """The data names a key that isn't loaded."""

    def __init__(self, *, purpose: str, key_id: str) -> None:
        super().__init__(f"The {purpose} key {key_id!r} is not loaded.")
        self.key_id = key_id


class DecryptionError(CryptoError):
    """The data was changed, moved to another record, or sealed with another key."""
