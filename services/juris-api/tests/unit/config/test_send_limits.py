from __future__ import annotations

import pytest
from pydantic import ValidationError

from config.send_limits import SendLimitSettings

NAMES = ["SEND_LIMIT_USER_PER_HOUR", "SEND_LIMIT_USER_PER_DAY", "SEND_LIMIT_GLOBAL_PER_DAY"]


@pytest.fixture(autouse=True)
def no_limits_in_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)


def test_the_defaults() -> None:
    settings = SendLimitSettings()
    assert [getattr(settings, name) for name in NAMES] == [10, 30, 100]


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("value", ["0", "7"])
def test_whole_numbers_are_accepted(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)
    assert getattr(SendLimitSettings(), name) == int(value)


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("value", ["-1", "1.5", "1.0", "1e2", " 7", "7\n", "", "ten", "true", "٣"])
def test_anything_else_fails_startup(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        SendLimitSettings()
