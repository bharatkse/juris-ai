"""
The real API as a process of its own, for test_approval_processes.py: only the
LLM, the judges and the MCP hop are scripted (as in hitl_helpers.py). Each
message "sent" is a line in SENT_FILE, which outlives a killed process.

    python -m tests.e2e.api_process <port>
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import uvicorn

from adapters.clients.mcp.registry import MCPServerRegistry
from adapters.persistence.sqlalchemy.session import admin_engine, engine
from agentic.agents.base import BaseAgent
from agentic.orchestration.orchestrator import AIOrchestrator
from api.schemas.chat import AIResponse
from core.dto.clients.mcp import MCPToolCallResult
from main import app
from tests.db_guard import require_test_postgres
from tests.e2e.conftest import hermetic_llm_patches
from tests.e2e.hitl_helpers import (
    DRAFT,
    SENT_TEXT,
    final_decision,
    scripted_boundaries,
    send_decision,
)

_resume = AIOrchestrator.resume


async def _send(
    self: MCPServerRegistry,
    *,
    server_name: str,
    tool_name: str,
    arguments: dict[str, object],
    approval_id: str | None = None,
    sender: object = None,
) -> MCPToolCallResult:
    with Path(os.environ["SENT_FILE"]).open("a") as sent:
        sent.write(f"{os.getpid()} {tool_name}\n")
    # After the message is out: where a killed process leaves nobody knowing.
    await asyncio.sleep(float(os.environ["ANSWER_DELAY_S"]))
    return MCPToolCallResult(
        tool_name=tool_name,
        server_name=server_name,
        is_error=False,
        content=[{"type": "text", "text": SENT_TEXT}],
    )


async def _slow_resume(self: AIOrchestrator, **kwargs: Any) -> AIResponse:
    # After the send's result is stored, before the agent goes on.
    await asyncio.sleep(float(os.environ.get("RESUME_DELAY_S", "0")))
    response = await _resume(self, **kwargs)
    # The graph has paused again or finished; nothing of it is in our tables yet.
    with Path(os.environ["RESUMED_FILE"]).open("a") as resumed:
        resumed.write(f"{os.getpid()}\n")
    await asyncio.sleep(float(os.environ.get("SAVE_DELAY_S", "0")))
    return response


def _recorded(reason: Any) -> Any:
    """The agent's reasoning, with the conversation it is given appended to SEEN_FILE."""

    async def fake(self: BaseAgent, *, request: Any, context: Any = ()) -> Any:
        with Path(os.environ["SEEN_FILE"]).open("a") as seen:
            seen.write(json.dumps([m.content for m in request.conversation.messages]) + "\n")
        return await reason(self, request=request, context=context)

    return fake


def main() -> None:
    for database_engine in (engine, admin_engine):
        require_test_postgres(database_engine, purpose="the e2e API process")

    known = {
        "send": send_decision(tool_name=os.environ.get("SEND_TOOL", "email_send")),
        "send-other": send_decision({**DRAFT, "to": "second@example.org"}),
        "final": final_decision(),
    }
    decisions = [known[name] for name in os.environ["DECISIONS"].split(",")]
    with (
        pytest.MonkeyPatch.context() as monkeypatch,
        hermetic_llm_patches(monkeypatch),
        scripted_boundaries(decisions, None),
        patch.object(MCPServerRegistry, "call_tool", _send),
        patch.object(AIOrchestrator, "resume", _slow_resume),
        patch.object(BaseAgent, "_reason", _recorded(BaseAgent._reason)),
    ):
        uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_config=None)


if __name__ == "__main__":
    main()
