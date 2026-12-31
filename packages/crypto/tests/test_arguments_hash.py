from __future__ import annotations

import pytest

from juris_crypto import arguments_hash


def test_the_order_of_the_keys_does_not_matter() -> None:
    assert arguments_hash({"a": 1, "b": {"c": "é", "d": [1.5, None]}}) == arguments_hash(
        {"b": {"d": [1.5, None], "c": "é"}, "a": 1}
    )


@pytest.mark.parametrize(
    "other", [{"a": "1"}, {"a": 1.0}, {"a": True}, {"A": 1}, {"a": [1]}, {"a": 1, "b": None}, {}]
)
def test_any_other_arguments_have_another_hash(other: dict[str, object]) -> None:
    assert arguments_hash(other) != arguments_hash({"a": 1})


def test_a_value_json_does_not_have_is_refused() -> None:
    with pytest.raises(ValueError, match="JSON"):
        arguments_hash({"a": float("nan")})
