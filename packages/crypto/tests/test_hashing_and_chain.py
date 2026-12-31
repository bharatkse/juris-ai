from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from juris_crypto import (
    GENESIS,
    KeyRing,
    UnknownKeyError,
    Value,
    canonical,
    chain_mac,
    keyed_hash,
    keyed_hashes,
    mac_matches,
    new_key_line,
    parse_keyring,
)

LINE_1 = new_key_line("k1")
LINE_2 = new_key_line("k2")
OLD = parse_keyring(LINE_1, purpose="chain")
ROTATED = parse_keyring(f"{LINE_2}\n{LINE_1}", purpose="chain")


def test_values_of_different_types_never_encode_alike() -> None:
    values: list[Value] = [1, "1", True, None, "", b"1", "null", "true"]

    encoded = {canonical({"a": value}) for value in values}

    assert len(encoded) == len(values)
    assert canonical({}) != canonical({"a": None})
    assert canonical({"a": "1", "b": "2"}) == canonical({"b": "2", "a": "1"})
    assert canonical({"a": '1","b":"2'}) != canonical({"a": "1", "b": "2"})


def test_a_time_encodes_the_same_in_every_zone() -> None:
    at = datetime(2026, 12, 30, 9, 30, 0, 123456, tzinfo=UTC)

    assert canonical({"at": at}) == canonical(
        {"at": at.astimezone(timezone(timedelta(hours=5, minutes=30)))}
    )
    with pytest.raises(TypeError, match="time zone"):
        canonical({"at": at.replace(tzinfo=None)})
    with pytest.raises(TypeError, match="float"):
        canonical({"a": 1.5})  # type: ignore[dict-item]


def test_a_keyed_hash_depends_on_the_key_the_field_and_the_value() -> None:
    first = keyed_hash(OLD, field="to", value="a@example.com")

    assert first == keyed_hash(OLD, field="to", value="a@example.com")
    others = [
        keyed_hash(OLD, field="cc", value="a@example.com"),
        keyed_hash(OLD, field="to", value="b@example.com"),
        keyed_hash(ROTATED, field="to", value="a@example.com"),
    ]
    assert first.digest not in {other.digest for other in others}


def test_a_search_covers_every_loaded_key() -> None:
    old = keyed_hash(OLD, field="to", value="a")
    new = keyed_hash(ROTATED, field="to", value="a")

    assert keyed_hashes(ROTATED, field="to", value="a") == [new, old]


@dataclass(frozen=True)
class _Row:
    sequence: int
    text: str
    key_id: str
    previous: bytes
    mac: bytes


def _append(rows: list[_Row], text: str, ring: KeyRing) -> None:
    previous = rows[-1].mac if rows else GENESIS
    sequence = len(rows) + 1
    mac = chain_mac(
        ring,
        key_id=ring.active_id,
        sequence=sequence,
        previous=previous,
        fields={"text": text},
    )
    rows.append(_Row(sequence, text, ring.active_id, previous, mac))


def _first_broken(rows: list[_Row], ring: KeyRing) -> int | None:
    previous = GENESIS
    for position, row in enumerate(rows, start=1):
        expected = chain_mac(
            ring,
            key_id=row.key_id,
            sequence=position,
            previous=previous,
            fields={"text": row.text},
        )
        if not mac_matches(expected, row.mac):
            return position
        previous = row.mac
    return None


def _chain() -> list[_Row]:
    rows: list[_Row] = []
    for text in ("a", "b", "c"):
        _append(rows, text, OLD)
    for text in ("d", "e"):
        _append(rows, text, ROTATED)
    return rows


def test_the_chain_goes_on_over_a_key_change() -> None:
    rows = _chain()

    assert [row.key_id for row in rows] == ["k1", "k1", "k1", "k2", "k2"]
    assert _first_broken(rows, ROTATED) is None
    # The old key is needed for as long as its records are verified.
    with pytest.raises(UnknownKeyError):
        _first_broken(rows, parse_keyring(LINE_2, purpose="chain"))


def test_changing_removing_or_moving_a_record_breaks_the_chain() -> None:
    rows = _chain()

    changed = [*rows[:1], replace(rows[1], text="B"), *rows[2:]]
    removed_first = rows[1:]
    removed_at_the_key_change = [*rows[:2], *rows[3:]]
    swapped = [rows[0], rows[2], rows[1], *rows[3:]]
    renamed_key = [*rows[:3], replace(rows[3], key_id="k1"), rows[4]]

    assert _first_broken(changed, ROTATED) == 2
    assert _first_broken(removed_first, ROTATED) == 1
    assert _first_broken(removed_at_the_key_change, ROTATED) == 3
    assert _first_broken(swapped, ROTATED) == 2
    assert _first_broken(renamed_key, ROTATED) == 4
    # Not visible from inside the chain: compare the end with a kept head.
    assert _first_broken(rows[:4], ROTATED) is None
