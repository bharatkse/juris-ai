"""Envelope encryption, key rings, keyed hashes and hash chains. See README.md."""

from juris_crypto.chain import GENESIS, chain_mac, mac_matches
from juris_crypto.encoding import Value, canonical
from juris_crypto.envelope import Sealed, WrappedKey, check_key, rewrap, seal, unseal
from juris_crypto.errors import (
    CryptoError,
    DecryptionError,
    KeyConfigurationError,
    UnknownKeyError,
)
from juris_crypto.hashing import KeyedHash, arguments_hash, keyed_hash, keyed_hashes
from juris_crypto.keyring import (
    KeyRing,
    load_keyring,
    new_key_line,
    parse_keyring,
    require_distinct,
)

__all__ = [
    "GENESIS",
    "CryptoError",
    "DecryptionError",
    "KeyConfigurationError",
    "KeyRing",
    "KeyedHash",
    "Sealed",
    "UnknownKeyError",
    "Value",
    "WrappedKey",
    "arguments_hash",
    "canonical",
    "chain_mac",
    "check_key",
    "keyed_hash",
    "keyed_hashes",
    "load_keyring",
    "mac_matches",
    "new_key_line",
    "parse_keyring",
    "require_distinct",
    "rewrap",
    "seal",
    "unseal",
]
