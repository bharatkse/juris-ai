"""
Runtime registry composition.

Creates the shared registries used by the AI runtime.

Responsibilities:

- Create the agent registry
- Create the tool registry

No business logic belongs in this module.
"""

from __future__ import annotations

from agentic.registry.agent import AgentRegistry
from agentic.registry.tool import ToolRegistry
from core.runtime_config import current_runtime_config
from wiring.containers import RegistryContainer


def create_registries() -> RegistryContainer:
    # The retriever is visible only while rag.enabled (runtime settings,
    # read per turn): the RAG guard for the planner, agent prompts and
    # tool execution.
    return RegistryContainer(
        agent_registry=AgentRegistry(),
        tool_registry=ToolRegistry(available=_tool_available),
    )


def _tool_available(name: str) -> bool:
    return name != "retriever" or current_runtime_config().rag_enabled
