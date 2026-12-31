"""The command that cancels unsent messages after a restore: what it asks, refuses and shows."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast

import pytest

from application.services.sends_after_restore import (
    CancelPlan,
    SendsAfterRestore,
    SendsChangedError,
    UnsentAction,
)
from wiring.cli.sends_after_restore import run

DATABASE = "some_test"
REASON = "restored the backup of Monday"
APPROVED = UnsentAction("approval-1", "email_send", datetime(2026, 12, 31, 9, 30, tzinfo=UTC))
WAITING = UnsentAction("approval-2", "slack_post", None)


class _Sends:
    def __init__(self, plan: CancelPlan, *, more_since: bool = False) -> None:
        self._plan = plan
        self._more_since = more_since
        self.cancelled: list[dict[str, Any]] = []

    async def plan(self) -> CancelPlan:
        return self._plan

    async def cancel(self, **arguments: Any) -> CancelPlan:
        if self._more_since:
            raise SendsChangedError
        self.cancelled.append(arguments)
        return self._plan


BOTH = CancelPlan(approved=(APPROVED,), waiting=(WAITING,))


async def _run(sends: _Sends, *argv: str, answer: str | None = DATABASE) -> int:
    def ask(_: str) -> str:
        if answer is None:
            raise EOFError
        return answer

    return await run(argv, sends=cast(SendsAfterRestore, sends), database=DATABASE, ask=ask)


async def test_without_confirm_it_only_shows_them(capsys: pytest.CaptureFixture[str]) -> None:
    sends = _Sends(BOTH)

    assert await _run(sends) == 0

    shown = capsys.readouterr().out
    assert "approval-1  email_send, approved 2026-12-31 09:30 UTC" in shown
    assert "approval-2  slack_post" in shown
    assert "Nothing was changed." in shown
    assert sends.cancelled == []


async def test_the_database_name_confirms_it() -> None:
    sends = _Sends(BOTH)

    assert await _run(sends, "--confirm", "--reason", f" {REASON} ", "--by", "ops") == 0

    assert sends.cancelled == [
        {"shown": BOTH, "with_waiting": False, "by": "ops", "reason": REASON}
    ]


@pytest.mark.parametrize("answer", ["", "yes", "another_test", None])
async def test_any_other_answer_changes_nothing(answer: str | None) -> None:
    sends = _Sends(BOTH)

    assert await _run(sends, "--confirm", "--reason", REASON, answer=answer) == 1
    assert sends.cancelled == []


@pytest.mark.parametrize("reason", ["", "   short   ", "x" * 501])
async def test_it_needs_a_reason(reason: str) -> None:
    sends = _Sends(BOTH)

    assert await _run(sends, "--confirm", "--reason", reason) == 1
    assert sends.cancelled == []


async def test_waiting_cards_alone_are_closed_only_if_asked() -> None:
    sends = _Sends(CancelPlan(approved=(), waiting=(WAITING,)))

    assert await _run(sends, "--confirm", "--reason", REASON, answer=None) == 0
    assert sends.cancelled == []

    assert await _run(sends, "--confirm", "--reason", REASON, "--waiting") == 0
    assert [call["with_waiting"] for call in sends.cancelled] == [True]


async def test_more_than_it_showed_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    assert await _run(_Sends(BOTH, more_since=True), "--confirm", "--reason", REASON) == 1
    assert "Is the API still running?" in capsys.readouterr().out
