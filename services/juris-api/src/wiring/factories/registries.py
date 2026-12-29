"""
Runtime registry composition.

Creates the shared registries used by the AI runtime.

Responsibilities:

- Create the agent registry
- Create the tool registry

No business logic belongs in this module.
"""

from __future__ import annotations

from adapters.clients.mcp.registry import MCPServerRegistry
from agentic.registry.agent import AgentRegistry
from agentic.registry.tool import ToolRegistry
from agentic.tools.messaging.email import GMAIL_SERVER_NAME, EmailSendTool, EmailTool
from agentic.tools.messaging.slack import SLACK_SERVER_NAME, SlackPostTool, SlackTool
from core.runtime_config import current_runtime_config
from wiring.containers import RegistryContainer

# The MCP server behind each tool that has one.
_MCP_SERVER_BY_TOOL = {
    EmailTool.name: GMAIL_SERVER_NAME,
    EmailSendTool.name: GMAIL_SERVER_NAME,
    SlackTool.name: SLACK_SERVER_NAME,
    SlackPostTool.name: SLACK_SERVER_NAME,
}


def create_registries(*, mcp_registry: MCPServerRegistry) -> RegistryContainer:
    # The retriever is visible only while rag.enabled (runtime settings,
    # read per turn): the RAG guard for the planner, agent prompts and
    # tool execution.
    return RegistryContainer(
        agent_registry=AgentRegistry(),
        tool_registry=ToolRegistry(
            available=_tool_available,
            # A server behind the MCP gateway that is not confirmed yet: its
            # tools are not offered, and MCPServerRegistry refuses the calls.
            offered=lambda name: (
                name not in _MCP_SERVER_BY_TOOL
                or mcp_registry.is_available(server_name=_MCP_SERVER_BY_TOOL[name])
            ),
        ),
    )


def _tool_available(name: str) -> bool:
    return name != "retriever" or current_runtime_config().rag_enabled
