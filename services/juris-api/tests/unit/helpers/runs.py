"""A RunTracker that records nothing."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager, nullcontext
from typing import Any


class UntrackedRuns:
    """What each run was tracked with is in ``runs``."""

    def __init__(self) -> None:
        self.runs: list[dict[str, Any]] = []

    def track(self, **run: Any) -> AbstractAsyncContextManager[None]:
        self.runs.append(run)
        return nullcontext()
