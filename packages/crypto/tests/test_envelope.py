from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from juris_crypto import (
    DecryptionError,
    KeyRing,
    Sealed,
    UnknownKeyError,
    WrappedKey,
    check_key,
    new_key_line,
    parse_keyring,
    rewrap,
    seal,
    unseal,
)

LINE_1 = new_key_line("k1")
LINE_2 = new_key_line("k2")
OLD = parse_keyring(LINE_1, purpose="content")
ROTATED = parse_keyring(f"{LINE_2}\n{LINE_1}", purpose="content")
NEW_ONLY = parse_keyring(LINE_2, purpose="content")

CONTEXT: dict[str, Any] = {"user": "user_1", "server": "s", "tool": "t", "kind": "received"}
TEXT = "To: someone@example.com — नमस्ते".encode()


def _seal(kek: KeyRing = OLD) -> Sealed:
    return seal(TEXT, record_id="r1", context=CONTEXT, kek=kek)


def test_what_is_sealed_opens_again() -> None:
    sealed = _seal()

    assert unseal(sealed, record_id="r1", context=CONTEXT, kek=OLD) == TEXT
    assert TEXT not in sealed.ciphertext


def test_every_record_has_its_own_data_key_and_nonce() -> None:
    first, second = _seal(), _seal()

    assert first.ciphertext != second.ciphertext
    assert first.key.wrapped != second.key.wrapped
    # One record's key doesn't open the other, even with equal fields.
    with pytest.raises(DecryptionError):
        unseal(replace(first, key=second.key), record_id="r1", context=CONTEXT, kek=OLD)


@pytest.mark.parametrize("name", [*CONTEXT, "record_id"])
def test_a_record_does_not_open_as_another(name: str) -> None:
    sealed = _seal()
    record_id = "r2" if name == "record_id" else "r1"
    context = CONTEXT if name == "record_id" else {**CONTEXT, name: "other"}

    with pytest.raises(DecryptionError):
        unseal(sealed, record_id=record_id, context=context, kek=OLD)


@pytest.mark.parametrize("position", [0, 12, -1])
@pytest.mark.parametrize("part", ["ciphertext", "wrapped"])
def test_a_changed_byte_is_noticed(part: str, position: int) -> None:
    sealed = _seal()

    def flip(data: bytes) -> bytes:
        changed = bytearray(data)
        changed[position] ^= 1
        return bytes(changed)

    if part == "ciphertext":
        changed = replace(sealed, ciphertext=flip(sealed.ciphertext))
    else:
        changed = replace(sealed, key=replace(sealed.key, wrapped=flip(sealed.key.wrapped)))
    with pytest.raises(DecryptionError):
        unseal(changed, record_id="r1", context=CONTEXT, kek=OLD)


@pytest.mark.parametrize("data", [b"", b"short"])
def test_truncated_data_is_a_decryption_error(data: bytes) -> None:
    with pytest.raises(DecryptionError):
        unseal(replace(_seal(), ciphertext=data), record_id="r1", context=CONTEXT, kek=OLD)


def test_another_version_is_refused() -> None:
    with pytest.raises(DecryptionError, match="unknown format"):
        unseal(replace(_seal(), version=2), record_id="r1", context=CONTEXT, kek=OLD)


def test_rotation_rewraps_the_key_and_leaves_the_ciphertext() -> None:
    sealed = _seal()

    # Between adding the new key and rewrapping, both open.
    assert unseal(sealed, record_id="r1", context=CONTEXT, kek=ROTATED) == TEXT
    assert _seal(ROTATED).key.key_id == "k2"
    with pytest.raises(UnknownKeyError):
        unseal(sealed, record_id="r1", context=CONTEXT, kek=NEW_ONLY)

    rewrapped = replace(sealed, key=rewrap(sealed.key, record_id="r1", kek=ROTATED))

    assert rewrapped.key.key_id == "k2"
    assert unseal(rewrapped, record_id="r1", context=CONTEXT, kek=NEW_ONLY) == TEXT


def test_a_key_can_be_checked_without_opening_the_record() -> None:
    key = _seal().key

    check_key(key, record_id="r1", kek=OLD)
    with pytest.raises(DecryptionError):
        check_key(key, record_id="r2", kek=OLD)
    # The right name for a different key: what a wrong backup looks like.
    impostor = parse_keyring(new_key_line("k1"), purpose="content")
    with pytest.raises(DecryptionError):
        check_key(key, record_id="r1", kek=impostor)
    with pytest.raises(DecryptionError):
        check_key(WrappedKey(key_id="k2", wrapped=key.wrapped), record_id="r1", kek=ROTATED)


def test_nothing_sealed_shows_in_a_repr_or_an_error() -> None:
    sealed = _seal()

    assert "ciphertext" not in repr(sealed) and "wrapped" not in repr(sealed.key)
    with pytest.raises(DecryptionError) as caught:
        unseal(sealed, record_id="r2", context=CONTEXT, kek=OLD)
    assert caught.value.__suppress_context__
    assert "someone" not in str(caught.value)


def test_reserved_names_are_refused() -> None:
    with pytest.raises(ValueError, match="underscore"):
        seal(TEXT, record_id="r1", context={"_record_id": "r2"}, kek=OLD)
