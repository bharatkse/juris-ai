"""CONVERSATION_PURGE_DAYS: a whole number of days, or empty for never."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from config.conversations import ConversationSettings
from config.settings import Settings


@pytest.fixture(autouse=True)
def unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CONVERSATION_PURGE_DAYS", raising=False)


def test_the_default_is_30_days() -> None:
    assert ConversationSettings().CONVERSATION_PURGE_DAYS == 30


@pytest.mark.parametrize(("value", "days"), [("1", 1), ("30", 30), ("36500", 36500), ("", None)])
def test_whole_days_or_empty(monkeypatch: pytest.MonkeyPatch, value: str, days: int | None) -> None:
    monkeypatch.setenv("CONVERSATION_PURGE_DAYS", value)

    assert ConversationSettings().CONVERSATION_PURGE_DAYS == days


@pytest.mark.parametrize(
    "value",
    [
        "0",
        "-1",
        "  ",
        "+5",
        "1.5",
        "30.0",
        "1e2",
        "1_000",
        "30d",
        "off",
        "none",
        "true",
        "٣٠",
        "36501",
    ],
)
def test_anything_else_stops_the_startup(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("CONVERSATION_PURGE_DAYS", value)

    with pytest.raises(ValidationError, match="CONVERSATION_PURGE_DAYS"):
        Settings()


@pytest.mark.parametrize("value", [True, False, 1.0, 0, -1])
def test_other_types_are_refused(value: object) -> None:
    with pytest.raises(ValidationError):
        ConversationSettings(CONVERSATION_PURGE_DAYS=value)
