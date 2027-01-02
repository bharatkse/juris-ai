"""One way to turn named values into bytes, so that equal bytes mean equal values."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime

Value = str | int | bool | bytes | datetime | None


def canonical(fields: Mapping[str, Value]) -> bytes:
    """
    Sorted, typed JSON. Each value carries its type, so 1 and "1", or None
    and a missing field, never encode alike. Datetimes are UTC microseconds,
    which is what Postgres stores.
    """

    return json.dumps(
        {name: _typed(value) for name, value in fields.items()},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")


def bound(fields: Mapping[str, Value], **reserved: Value) -> bytes:
    """`fields` with the package's own values, whose names the caller can't use."""

    if any(name.startswith("_") for name in fields):
        raise ValueError("A field name can't start with an underscore.")
    return canonical({**fields, **{f"_{name}": value for name, value in reserved.items()}})


def _typed(value: Value) -> list[str | int | bool | None]:
    if value is None:
        return ["null"]
    if isinstance(value, bool):
        return ["bool", value]
    if isinstance(value, str):
        return ["str", value]
    if isinstance(value, int):
        return ["int", value]
    if isinstance(value, bytes):
        return ["bytes", value.hex()]
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise TypeError("A datetime needs a time zone.")
        return ["time", value.astimezone(UTC).isoformat(timespec="microseconds")]
    raise TypeError(f"Can't encode a {type(value).__name__}.")
