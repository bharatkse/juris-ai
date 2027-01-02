"""
E2E: approved sends across real API processes: one killed between the send and
storing its result, then restarted; and two that are asked to resume the same
approval at once.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient, HTTPError

from adapters.persistence.sqlalchemy.models.send_slot import SendSlot
from adapters.persistence.sqlalchemy.session import dispose_engine, session_factory
from config.settings import get_settings
from core.constants import TOOL_RESULT_KEY
from core.enums import AgentActionStatusEnum
from tests.e2e.approving_client import ApprovingClient
from tests.e2e.conftest import register_and_login
from tests.e2e.hitl_helpers import DRAFT, FINAL_ANSWER, start_pending_send
from tests.e2e.processes import free_port, python_process, wait_for_port
from tests.e2e.test_hitl_resume_concurrency import (
    commit_decision_only,
    fetch_action,
    set_action,
)

BACKEND = Path(__file__).resolve().parents[2]


class ApiProcesses:
    def __init__(self, tmp_path: Path) -> None:
        self._tmp_path = tmp_path
        self._running = ExitStack()
        self._count = 0
        self.sent_file = tmp_path / "sent.txt"
        self.sent_file.touch()
        self.resumed_file = tmp_path / "resumed.txt"
        self.seen_file = tmp_path / "seen.txt"

    @property
    def sent(self) -> list[str]:
        return self.sent_file.read_text().splitlines()

    @property
    def seen(self) -> list[str]:
        """The conversation as the model was last given it."""

        return list(json.loads(self.seen_file.read_text().splitlines()[-1]))

    def launch(
        self,
        *,
        decisions: str,
        answer_delay_s: float = 0,
        resume_delay_s: float = 0,
        save_delay_s: float = 0,
        tool: str = "email_send",
    ) -> tuple[subprocess.Popen[bytes], int, Path]:
        self._count += 1
        port, log = free_port(), self._tmp_path / f"api-{self._count}.log"
        process = self._running.enter_context(
            python_process(
                ["-m", "tests.e2e.api_process", str(port)],
                cwd=BACKEND,
                env={
                    **os.environ,
                    "PYTHONPATH": f"src{os.pathsep}.",
                    "RAG_ENABLED": "false",
                    "ENABLE_MESSAGING_TOOLS": "true",
                    "SENT_FILE": str(self.sent_file),
                    "DECISIONS": decisions,
                    "ANSWER_DELAY_S": str(answer_delay_s),
                    "RESUME_DELAY_S": str(resume_delay_s),
                    "SAVE_DELAY_S": str(save_delay_s),
                    "RESUMED_FILE": str(self.resumed_file),
                    "SEEN_FILE": str(self.seen_file),
                    "SEND_TOOL": tool,
                },
                log=log,
            )
        )
        return process, port, log

    async def start(self, **options: Any) -> tuple[subprocess.Popen[bytes], AsyncClient]:
        process, port, log = self.launch(**options)
        await wait_for_port(port, process, log)
        return process, self._client(port)

    @staticmethod
    def _client(port: int) -> AsyncClient:
        return ApprovingClient(base_url=f"http://127.0.0.1:{port}", timeout=60)

    async def __aenter__(self) -> ApiProcesses:
        await dispose_engine()  # connections of another test's event loop
        return self

    async def __aexit__(self, *_: object) -> None:
        self._running.close()
        await dispose_engine()


async def _pending(client: AsyncClient) -> tuple[dict, str, str]:
    user = await register_and_login(client)
    conversation = await client.post("/api/v1/conversations", json={}, headers=user["headers"])
    conversation_id = conversation.json()["data"]["id"]
    approval = await start_pending_send(client, user=user, conversation_id=conversation_id)
    return user, conversation_id, approval["approval_id"]


async def _messages(client: AsyncClient, user: dict, conversation_id: str) -> list[dict[str, Any]]:
    response = await client.get(
        f"/api/v1/conversations/{conversation_id}/messages", headers=user["headers"]
    )
    assert response.status_code == 200, response.text
    return list(response.json()["data"]["items"])


@pytest.mark.asyncio
async def test_a_process_killed_after_the_send_never_sends_again(tmp_path: Path) -> None:
    async with ApiProcesses(tmp_path) as apis:
        process, client = await apis.start(decisions="send,final", answer_delay_s=600)
        async with client:
            user, conversation_id, approval_id = await _pending(client)
            approving = asyncio.create_task(
                client.post(
                    f"/api/v1/approvals/{approval_id}",
                    json={"decision": "approve"},
                    headers=user["headers"],
                )
            )
            async with asyncio.timeout(30):
                while not apis.sent:
                    await asyncio.sleep(0.05)
            process.kill()
            process.wait(timeout=10)
            with pytest.raises(Exception, match=""):
                await approving

        _, client = await apis.start(decisions="final", answer_delay_s=0)
        async with client:

            async def card() -> tuple[str, str, bool]:
                approval = (await _messages(client, user, conversation_id))[1]["metadata"][
                    "approval"
                ]
                assert approval["status"] == "approved"
                return approval["resume_status"], approval["send_outcome"], approval["can_retry"]

            async def refused() -> str:
                response = await client.post(
                    f"/api/v1/approvals/{approval_id}/resume", headers=user["headers"]
                )
                assert response.status_code == 409, response.text
                return str(response.json()["error"]["code"])

            async def force_status() -> int:
                response = await client.post(
                    f"/api/v1/approvals/{approval_id}/resume",
                    params={"force": "true"},
                    headers=user["headers"],
                )
                return response.status_code

            async def claimed(seconds_ago: float) -> None:
                await set_action(
                    approval_id, updated_at=datetime.now(UTC) - timedelta(seconds=seconds_ago)
                )

            # Both sides of the limit, set in the row instead of waited for.
            limit = get_settings().mcp_gateway.sending_shown_s
            await claimed(limit - 30)
            assert await card() == ("in_progress", "sending", False)
            assert await refused() == "APPROVAL_RESUME_IN_PROGRESS"
            assert await force_status() == 422

            for seconds_ago in (limit + 1, 7 * 24 * 3600):
                await claimed(seconds_ago)
                assert await card() == ("failed", "unknown", False)
                assert await refused() == "APPROVAL_OUTCOME_UNKNOWN"
                assert await force_status() == 422

    assert len(apis.sent) == 1
    # It may have been sent, so it still counts towards the limits.
    async with session_factory() as session:
        assert await session.get(SendSlot, (await fetch_action(approval_id)).id) is not None


@pytest.mark.asyncio
async def test_two_processes_resuming_one_approval_send_once(tmp_path: Path) -> None:
    async with ApiProcesses(tmp_path) as apis:
        (_, first), (_, second) = await asyncio.gather(
            apis.start(decisions="send,final", answer_delay_s=0.5),
            apis.start(decisions="final", answer_delay_s=0.5),
        )
        async with first, second:
            user, conversation_id, approval_id = await _pending(first)
            await commit_decision_only(approval_id, user["user_id"])

            responses = await asyncio.gather(
                *(
                    client.post(f"/api/v1/approvals/{approval_id}/resume", headers=user["headers"])
                    for client in (first, second, first, second)
                )
            )

            codes = [
                response.json()["error"]["code"]
                for response in responses
                if response.status_code == 409
            ]
            (done,) = (response for response in responses if response.status_code == 200)
            assert done.json()["data"]["send_outcome"] == "sent"
            assert len(codes) == 3
            assert set(codes) <= {"APPROVAL_RESUME_IN_PROGRESS", "APPROVAL_RESUME_NOT_ALLOWED"}

            messages = await _messages(second, user, conversation_id)
            assert [message["content"] for message in messages[2:]] == [FINAL_ANSWER]

        assert (await fetch_action(approval_id)).status is AgentActionStatusEnum.COMPLETED
    assert len(apis.sent) == 1


@pytest.mark.parametrize("tool", ["email_send", "slack_post"])
@pytest.mark.asyncio
async def test_a_restart_between_send_and_resume_does_not_lead_to_a_second_card(
    tmp_path: Path, tool: str
) -> None:
    """The new process knows the send only from its stored action."""

    async with ApiProcesses(tmp_path) as apis:
        process, client = await apis.start(decisions="send", resume_delay_s=600, tool=tool)
        async with client:
            user, conversation_id, approval_id = await _pending(client)
            approving = asyncio.create_task(
                client.post(
                    f"/api/v1/approvals/{approval_id}",
                    json={"decision": "approve"},
                    headers=user["headers"],
                )
            )
            async with asyncio.timeout(30):
                while TOOL_RESULT_KEY not in ((await fetch_action(approval_id)).result or {}):
                    await asyncio.sleep(0.05)
            process.kill()
            process.wait(timeout=10)
            with pytest.raises(HTTPError):
                await approving

        # The repeat, the answer.
        _, client = await apis.start(decisions="send,final", tool=tool)
        async with client:
            await set_action(approval_id, updated_at=datetime.now(UTC) - timedelta(hours=1))
            resumed = await client.post(
                f"/api/v1/approvals/{approval_id}/resume", headers=user["headers"]
            )
            assert resumed.status_code == 200, resumed.text
            assert resumed.json()["data"]["resume_status"] == "completed"

            messages = await _messages(client, user, conversation_id)
            assert [message["content"] for message in messages[2:]] == [FINAL_ANSWER]
            assert "approval" not in messages[-1]["metadata"]

    assert len(apis.sent) == 1


@pytest.mark.asyncio
async def test_a_process_killed_after_the_second_pause_leaves_the_second_message_unsent(
    tmp_path: Path,
) -> None:
    """
    The graph waits for a second approval that was never stored. The retry
    must ask for it, and must not take the first message's result for it.
    """

    async with ApiProcesses(tmp_path) as apis:
        process, client = await apis.start(decisions="send,send-other", save_delay_s=600)
        async with client:
            user, conversation_id, first = await _pending(client)
            approving = asyncio.create_task(
                client.post(
                    f"/api/v1/approvals/{first}",
                    json={"decision": "approve"},
                    headers=user["headers"],
                )
            )
            async with asyncio.timeout(30):
                while not apis.resumed_file.exists():
                    await asyncio.sleep(0.05)
            process.kill()
            process.wait(timeout=10)
            with pytest.raises(HTTPError):
                await approving
        assert len(apis.sent) == 1

        # One decision, for after the second approval: the first two are saved.
        _, client = await apis.start(decisions="final")
        async with client:
            await set_action(first, updated_at=datetime.now(UTC) - timedelta(hours=1))
            resumed = await client.post(
                f"/api/v1/approvals/{first}/resume", headers=user["headers"]
            )
            assert resumed.status_code == 200, resumed.text
            assert len(apis.sent) == 1

            card = (await _messages(client, user, conversation_id))[-1]["metadata"]["approval"]
            second = card["approval_id"]
            assert (second != first, card["status"]) == (True, "waiting")
            assert (await fetch_action(second)).parameters["to"] == "second@example.org"

            done = await client.post(
                f"/api/v1/approvals/{second}",
                json={"decision": "approve"},
                headers=user["headers"],
            )
            assert done.json()["data"]["send_outcome"] == "sent"
            messages = await _messages(client, user, conversation_id)
            assert messages[-1]["content"] == FINAL_ANSWER

    assert len(apis.sent) == 2


@pytest.mark.parametrize(
    ("killed", "note"),
    [
        ({"resume_delay_s": 600}, "sent"),
        ({"answer_delay_s": 600}, "may have been sent; there was no confirmation"),
    ],
    ids=["sent", "unknown"],
)
@pytest.mark.asyncio
async def test_after_a_kill_the_next_turn_knows_of_the_send(
    tmp_path: Path, killed: dict[str, float], note: str
) -> None:
    """
    Nobody was left to save an answer. The user asks for the same email again:
    the agent is told what became of the first before it proposes another.
    """

    async with ApiProcesses(tmp_path) as apis:
        process, client = await apis.start(decisions="send", **killed)
        async with client:
            user, conversation_id, first = await _pending(client)
            approving = asyncio.create_task(
                client.post(
                    f"/api/v1/approvals/{first}",
                    json={"decision": "approve"},
                    headers=user["headers"],
                )
            )
            async with asyncio.timeout(30):
                while not apis.sent or (
                    note == "sent"
                    and TOOL_RESULT_KEY not in ((await fetch_action(first)).result or {})
                ):
                    await asyncio.sleep(0.05)
            process.kill()
            process.wait(timeout=10)
            with pytest.raises(HTTPError):
                await approving

        _, client = await apis.start(decisions="send")
        async with client:
            second = await start_pending_send(client, user=user, conversation_id=conversation_id)
            line = f'- email "{DRAFT["subject"]}": {note}'
            assert [line in message for message in apis.seen].count(True) == 1

            # A card of its own, and nothing out without its approval.
            assert second["approval_id"] != first
            assert len(apis.sent) == 1
            # Not shown to the user.
            shown = await _messages(client, user, conversation_id)
            assert not any("sent_messages" in message["content"] for message in shown)
