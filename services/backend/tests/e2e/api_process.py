"""
The real API as a process of its own, for test_approval_processes.py: only the
LLM, the judges and the MCP hop are scripted (as in hitl_helpers.py). Each
message "sent" is a line in SENT_FILE, which outlives a killed process.

    python -m tests.e2e.api_process <port>
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import uvicorn

from adapters.clients.mcp.registry import MCPServerRegistry
from adapters.persistence.sqlalchemy.session import admin_engine, engine
from agentic.orchestration.orchestrator import AIOrchestrator
from api.schemas.chat import AIResponse
from core.dto.clients.mcp import MCPToolCallResult
from main import app
from tests.db_guard import require_test_postgres
from tests.e2e.conftest import hermetic_llm_patches
from tests.e2e.hitl_helpers import (
    SENT_TEXT,
    final_decision,
    scripted_boundaries,
    send_decision,
)

_resume = AIOrchestrator.resume


async def _send(
    self: MCPServerRegistry, *, server_name: str, tool_name: str, arguments: dict[str, object]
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
    return await _resume(self, **kwargs)


def main() -> None:
    for database_engine in (engine, admin_engine):
        require_test_postgres(database_engine, purpose="the e2e API process")

    decisions = [
        send_decision(tool_name=os.environ.get("SEND_TOOL", "email_send"))
        if name == "send"
        else final_decision()
        for name in os.environ["DECISIONS"].split(",")
    ]
    with (
        pytest.MonkeyPatch.context() as monkeypatch,
        hermetic_llm_patches(monkeypatch),
        scripted_boundaries(decisions, None),
        patch.object(MCPServerRegistry, "call_tool", _send),
        patch.object(AIOrchestrator, "resume", _slow_resume),
    ):
        uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_config=None)


if __name__ == "__main__":
    main()
