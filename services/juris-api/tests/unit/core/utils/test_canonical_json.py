from __future__ import annotations

import pytest

from core.utils.canonical_json import canonical_json


def test_key_order_does_not_matter_at_any_depth() -> None:
    assert canonical_json({"a": 1, "b": {"c": 2, "d": 3}}) == canonical_json(
        {"b": {"d": 3, "c": 2}, "a": 1}
    )


@pytest.mark.parametrize(
    "other",
    [{"to": "b@example.com"}, {"to": ["a@example.com"]}, {"to": "a@example.com", "cc": None}],
)
def test_different_arguments_differ(other: dict) -> None:
    assert canonical_json({"to": "a@example.com"}) != canonical_json(other)
