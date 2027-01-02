"""
Work a paused turn must not do twice.

LangGraph runs a paused node again from the top when it is resumed. What is
wrapped in saved_step() runs once: its result is kept with the turn's
checkpoints, and a replay gets that result back. LangGraph waits for the save
before the paused run returns, so it is stored before the user can see an
approval card; a save that fails fails the run. Deleting the conversation
deletes it (repositories/agent_run.py).

LangGraph finds a saved result by the step's name and its position among all of
the node's saved steps. So a release that adds, removes or reorders one raises
SAVED_STEPS, which is kept in the turn's state: a turn paused before it goes on
with the steps it has (``version`` below), and the steps' names differ, so that
neither release can take the result of another step for its own.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from langgraph.config import var_child_runnable_config
from langgraph.func import task as langgraph_task

T = TypeVar("T")

# 1: the agent's decisions, its tool calls, and what was already sent.
# 2: also whether there is a library, the searches the runtime makes itself, the
#    coverage verdict, the rewrite of a cut-off answer and the quality scores:
#    everything that decides which way the step goes.
SAVED_STEPS = 2


def step_name(name: str, version: int) -> str:
    return name if version == 1 else f"{name}_v{version}"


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


async def saved_since_2(
    name: str,
    version: int,
    work: Callable[[], Awaitable[T]],
    *,
    dump: Callable[[T], Any] | None = None,
    load: Callable[[Any], T] | None = None,
) -> T:
    """
    A step that a turn paused under version 1 doesn't have: its work is done
    again. ``dump`` and ``load`` turn a result into plain JSON types and back.
    """

    if version == 1 or var_child_runnable_config.get() is None:
        return await work()

    async def plain() -> Any:
        result = await work()
        return dump(result) if dump else result

    saved = await saved_step(step_name(name, version), plain)
    return load(saved) if load else saved
