"""
What the execution runtime needs from the host around a graph run: a record of
the conversation it belongs to, and a way to stop it when that is deleted.
"""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from typing import Protocol


class RunTracker(Protocol):
    def track(
        self, *, thread_id: str, conversation_id: str, user_id: str, limit_s: float
    ) -> AbstractAsyncContextManager[None]:
        """
        Around everything that may write the thread's state, for at most limit_s.
        Raises core.exceptions.httpx.ConversationDeletedError when the
        conversation is deleted: before anything runs, or by stopping the run.
        """
        ...
