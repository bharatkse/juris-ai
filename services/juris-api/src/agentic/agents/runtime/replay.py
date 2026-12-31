"""
Work a paused turn must not do twice.

LangGraph runs a paused node again from the top when it is resumed. What is
wrapped in saved_step() runs once: its result is kept with the turn's
checkpoints, and a replay gets that result back. LangGraph waits for the save
before the paused run returns, so it is stored before the user can see an
approval card; a save that fails fails the run. Deleting the conversation
deletes it (repositories/agent_run.py).

LangGraph finds a saved result by the step's name and its position among the
node's saved steps. Rename every step when a release adds, removes or reorders
one: a turn paused before the release then does the work again, instead of
getting the result of another step.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from langgraph.config import var_child_runnable_config
from langgraph.func import task as langgraph_task

T = TypeVar("T")


async def saved_step(name: str, work: Callable[[], Awaitable[T]]) -> T:
    """
    ``work``'s result, from the checkpoint if this turn already did it. The
    result must be plain JSON types.

    Without a running graph (unit tests call the runtime directly) there is
    nothing to replay, and @task would raise, so the work is simply done.
    """

    if var_child_runnable_config.get() is None:
        return await work()

    # Any: mypy can't infer @task's types once it has a name.
    saved: Any = langgraph_task(name=name)

    @saved
    async def step() -> T:
        return await work()

    result: T = await step()
    return result
