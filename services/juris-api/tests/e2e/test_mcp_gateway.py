"""
E2E: juris-api -> mcp-gateway -> sandbox MCP server, over real HTTP.

The gateway (services/mcp-gateway) and the sandbox server
(services/mcp-sandbox-messaging) run as their own processes, the API's JWKS is
served on a socket, and a small SMTP server here receives the mail. What's
patched is what tests/e2e/hitl_helpers.py patches (LLM and judge), not the
MCP hop.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
from collections.abc import AsyncIterator, Iterator
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from email import message_from_string
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx2
import jwt
import pytest
import pytest_asyncio
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from httpx import AsyncClient, Response
from juris_crypto import arguments_hash, new_key_line
from pydantic import SecretStr
from sqlalchemy import select, update

from adapters.clients.mcp.registry import MCPServerRegistry
from adapters.persistence.sqlalchemy.models.agent_action import AgentAction
from adapters.persistence.sqlalchemy.models.approval import Approval
from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.repositories.message import MessageRepository
from adapters.persistence.sqlalchemy.session import session_factory
from adapters.security.gateway_token import ApprovalClaim, GatewayTokenIssuer
from agentic.agents.runtime.lifecycle.termination import TerminationReason, message_for
from agentic.orchestration.orchestrator import AIOrchestrator
from application.services.message import MessageService
from application.services.sends_after_restore import SendsAfterRestore
from config.mcp_gateway import MCPGatewaySettings
from config.settings import get_settings
from core.constants import TOOL_RESULT_KEY
from core.dto.clients.mcp import MCPCallOutcome
from core.enums import AgentActionStatusEnum
from core.exceptions.mcp import MCPOutcomeUnknownError, MCPToolCallError
from core.request_context import acting_agent, bind_request_context
from main import app as fastapi_app
from tests.e2e.gateway_audit import PostgresServer, postgres_server
from tests.e2e.hitl_helpers import (
    DRAFT,
    FINAL_ANSWER,
    approve_then_final_script,
    final_decision,
    legal_agent_may_send,
    scripted_boundaries,
    sent_arguments,
    start_pending_send,
)
from tests.e2e.processes import free_port, python_process, wait_for_port
from wiring import mcp_gateway
from wiring.cli.sends_after_restore import run as cancel_command
from wiring.factories.access_policy import get_policy_engine
from wiring.factories.mcp import build_mcp_registry

SERVICES = Path(__file__).resolve().parents[3]


def _clean_env(**env: str) -> dict[str, str]:
    """Only what a process needs: nothing of the backend's settings."""

    return {name: os.environ[name] for name in ("PATH", "HOME") if name in os.environ} | env


@dataclass
class MailServer:
    """Accepts mail like Mailpit; can hold back its answer to a message."""

    port: int = 0
    messages: list[str] = field(default_factory=list)
    answer_delay_s: float = 0
    hang_up_after_message: bool = False

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async def reply(text: str) -> None:
            writer.write(f"{text}\r\n".encode())
            await writer.drain()

        try:
            await reply("220 test")
            while line := (await reader.readline()).decode().strip():
                command = line.split()[0].upper()
                if command == "DATA":
                    await reply("354 go ahead")
                    data = (await reader.readuntil(b"\r\n.\r\n")).decode()
                    self.messages.append(data.removesuffix("\r\n.\r\n"))
                    if self.hang_up_after_message:
                        break
                    await asyncio.sleep(self.answer_delay_s)
                    await reply("250 accepted")
                elif command == "QUIT":
                    await reply("221 bye")
                    break
                else:
                    await reply("250 ok")
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()


@dataclass
class Stack:
    mail: MailServer
    gateway_port: int
    gateway_env: dict[str, str]
    gateway_log: Path
    _running: ExitStack[bool | None] = field(default_factory=ExitStack)
    _gateway: subprocess.Popen[bytes] | None = None

    @property
    def gateway_url(self) -> str:
        return f"http://127.0.0.1:{self.gateway_port}"

    async def start_gateway(self) -> None:
        self._gateway = self._running.enter_context(
            python_process(
                [
                    "-m",
                    "uvicorn",
                    "--factory",
                    "mcp_gateway.main:app",
                    "--port",
                    str(self.gateway_port),
                ],
                cwd=SERVICES / "mcp-gateway",
                env=_clean_env(**self.gateway_env),
                log=self.gateway_log,
            )
        )
        await wait_for_port(self.gateway_port, self._gateway, self.gateway_log)

    def stop_gateway(self) -> None:
        self._running.close()

    def kill_gateway(self) -> None:
        assert self._gateway is not None
        self._gateway.kill()


@pytest_asyncio.fixture
async def mail() -> AsyncIterator[MailServer]:
    server = MailServer()
    listener = await asyncio.start_server(server.handle, "127.0.0.1", 0)
    server.port = listener.sockets[0].getsockname()[1]
    yield server
    listener.close()


@pytest.fixture(scope="module")
def audit_server() -> Iterator[PostgresServer]:
    """A Postgres of the gateway's own: its roles belong to a whole server."""

    with postgres_server() as server:
        yield server


@pytest.fixture
def audit_env(audit_server: PostgresServer, tmp_path: Path) -> dict[str, str]:
    """What the gateway needs to record calls, without which it doesn't start."""

    database = audit_server.migrated_database()
    return {
        "MCP_GATEWAY_AUDIT_DATABASE_URL": audit_server.url(database, "mcp_gateway_writer"),
        "MCP_GATEWAY_AUDIT_OPERATOR_DATABASE_URL": audit_server.url(
            database, "mcp_gateway_operator"
        ),
        "MCP_GATEWAY_AUDIT_CONTENT_KEYS": new_key_line("content-1"),
        "MCP_GATEWAY_AUDIT_INDEX_KEYS": new_key_line("index-1"),
        "MCP_GATEWAY_AUDIT_CHAIN_KEYS": new_key_line("chain-1"),
        "MCP_GATEWAY_AUDIT_OUTBOX_DIR": str(tmp_path / "outbox"),
    }


@pytest_asyncio.fixture
async def stack_without_gateway(
    mail: MailServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    audit_env: dict[str, str],
) -> AsyncIterator[Stack]:
    """
    Everything outside the API but the gateway, which the API is already
    configured for. Must be requested before e2e_client: the app reads its
    settings at startup.
    """

    api_port, gateway_port, sandbox_port = (free_port() for _ in range(3))
    gateway_url = f"http://127.0.0.1:{gateway_port}"
    sandbox_origin = f"http://127.0.0.1:{sandbox_port}"
    key = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    # So that a gateway which comes up is noticed at once.
    monkeypatch.setattr(mcp_gateway, "_CHECK_INTERVAL_S", 0.2)
    monkeypatch.setattr(
        get_settings(),
        "mcp_gateway",
        MCPGatewaySettings(
            MCP_GATEWAY_ENABLED=True,
            MCP_GATEWAY_URL=gateway_url,
            MCP_GATEWAY_ROUTES={"gmail": "sandbox-messaging"},
            MCP_GATEWAY_SIGNING_KEY=SecretStr(key.decode()),
        ),
    )

    # The real app on a socket, for its JWKS route only: e2e_client runs its
    # lifespan, which puts the token issuer on app.state.
    api = uvicorn.Server(
        uvicorn.Config(
            fastapi_app, host="127.0.0.1", port=api_port, lifespan="off", log_config=None
        )
    )
    api_task = asyncio.create_task(api.serve())

    sandbox_log, gateway_log = tmp_path / "sandbox.log", tmp_path / "gateway.log"
    with python_process(
        ["server.py"],
        cwd=SERVICES / "mcp-sandbox-messaging",
        env=_clean_env(
            SANDBOX_MCP_PORT=str(sandbox_port),
            SANDBOX_SMTP_HOST="127.0.0.1",
            SANDBOX_SMTP_PORT=str(mail.port),
        ),
        log=sandbox_log,
    ) as sandbox:
        await wait_for_port(sandbox_port, sandbox, sandbox_log)
        running = Stack(
            mail=mail,
            gateway_port=gateway_port,
            gateway_log=gateway_log,
            gateway_env={
                "PYTHONPATH": "src",
                "MCP_GATEWAY_ENVIRONMENT": "testing",
                "MCP_GATEWAY_JWKS_URL": f"http://127.0.0.1:{api_port}/api/v1/.well-known/jwks.json",
                "MCP_GATEWAY_UPSTREAM_URLS": f'{{"sandbox-messaging": "{sandbox_origin}/mcp"}}',
                "MCP_GATEWAY_EGRESS_ALLOWLIST": sandbox_origin,
                "MCP_GATEWAY_UPSTREAM_CALL_TIMEOUT_S": "2",
                "MCP_GATEWAY_LOG_LEVEL": "DEBUG",
                **audit_env,
            },
        )
        yield running
        running.stop_gateway()

    api.should_exit = True
    await api_task


@pytest_asyncio.fixture
async def stack(stack_without_gateway: Stack) -> Stack:
    await stack_without_gateway.start_gateway()
    return stack_without_gateway


@pytest.fixture
def issued(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every token the API signs."""

    tokens: list[str] = []
    original = GatewayTokenIssuer.issue

    def issue(self: GatewayTokenIssuer, **claims: Any) -> str:
        tokens.append(original(self, **claims))
        return tokens[-1]

    monkeypatch.setattr(GatewayTokenIssuer, "issue", issue)
    return tokens


@pytest_asyncio.fixture
async def may_send() -> AsyncIterator[None]:
    async with legal_agent_may_send():
        yield


async def _answers(conversation_id: str) -> list[str]:
    async with session_factory() as session:
        messages = await MessageService(
            session=session, repository=MessageRepository(session=session)
        ).list(conversation_id=conversation_id, limit=20)
    return [
        message.content
        for message in messages
        if (message.message_metadata or {}).get("resumed_agent_action_id")
    ]


async def _card(client: AsyncClient, conversation_id: str, user: dict) -> tuple[str, str, bool]:
    """What a reloaded conversation shows about its approval."""

    response = await client.get(
        f"/api/v1/conversations/{conversation_id}/messages", headers=user["headers"]
    )
    (approval,) = (
        message["metadata"]["approval"]
        for message in response.json()["data"]["items"]
        if message["metadata"].get("approval")
    )
    assert approval["status"] == "approved"
    return approval["resume_status"], approval["send_outcome"], approval["can_retry"]


@pytest.mark.asyncio
async def test_a_sandbox_tool_sends_once_per_approval(
    stack: Stack, e2e_client: AsyncClient, registered_user: dict, issued: list[str]
) -> None:
    registry = build_mcp_registry(mcp_gateway=fastapi_app.state.mcp_gateway)

    with bind_request_context() as context, acting_agent("legal"):
        context.user_id = registered_user["user_id"]
        tools = await registry.client_for(server_name="gmail").list_tools()
        with pytest.raises(MCPToolCallError) as refused:
            await registry.call_tool(
                server_name="gmail", tool_name="send_message", arguments=sent_arguments(DRAFT)
            )
        assert refused.value.outcome is MCPCallOutcome.NOT_SENT
        assert stack.mail.messages == [], "sent without an approval"

        approved: dict[str, Any] = {
            "server_name": "gmail",
            "tool_name": "send_message",
            "arguments": sent_arguments(DRAFT),
            "approval_id": f"appr_{registered_user['user_id']}",
        }
        result = await registry.call_tool(**approved)
        # A new token for the same approval.
        with pytest.raises(MCPOutcomeUnknownError):
            await registry.call_tool(**approved)

    assert [tool.name for tool in tools] == ["send_message", "chat_postMessage"]
    assert not result.is_error, result.as_text()
    assert len(stack.mail.messages) == 1
    assert len(set(issued)) == len(issued) == 4


@pytest.mark.asyncio
async def test_an_admin_opens_what_a_call_carried_and_it_shows(
    stack: Stack, e2e_client: AsyncClient, registered_user: dict, second_registered_user: dict
) -> None:
    registry = build_mcp_registry(mcp_gateway=fastapi_app.state.mcp_gateway)
    with bind_request_context() as context, acting_agent("legal"):
        context.user_id = registered_user["user_id"]
        await registry.call_tool(
            server_name="gmail",
            tool_name="send_message",
            arguments=sent_arguments(DRAFT),
            approval_id=f"appr_{registered_user['user_id']}",
        )
    calls = "/api/v1/admin/mcp-calls"
    admin, reason = second_registered_user, {"reason": "Complaint 4711"}
    refused = await e2e_client.get(calls, headers=admin["headers"])
    assert refused.status_code == 403
    await _become_admin(admin)

    listed = await e2e_client.get(calls, headers=admin["headers"])
    found = await e2e_client.post(
        f"{calls}/search", json={"recipient": DRAFT["to"], **reason}, headers=admin["headers"]
    )
    (call,) = listed.json()["data"]["items"]
    assert found.json()["data"]["items"] == [call]
    assert (call["user_id"], call["tool"], call["outcome"], call["content"]) == (
        registered_user["user_id"],
        "send_message",
        "completed",
        "kept",
    )
    assert DRAFT["to"] not in listed.text

    opened = await e2e_client.post(
        f"{calls}/{call['call_id']}/open", json=reason, headers=admin["headers"]
    )
    body = opened.json()["data"]
    assert body["request"]["arguments"] == sent_arguments(DRAFT)
    assert body["result"]
    assert [entry["user_id"] for entry in body["opened"]] == [admin["user_id"]]
    # The gateway erases in time, so a purge date may be promised.
    assert fastapi_app.state.mcp_gateway.erases_within(30)

    stack.kill_gateway()
    gone = await e2e_client.get(calls, headers=admin["headers"])
    assert (gone.status_code, gone.json()["error"]["code"]) == (503, "MCP_AUDIT_UNAVAILABLE")


@pytest.mark.asyncio
async def test_approved_draft_is_sent_through_the_gateway(
    stack: Stack,
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    may_send: None,
    issued: list[str],
) -> None:
    with scripted_boundaries(approve_then_final_script(), None):
        approval = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )
        assert stack.mail.messages == []
        response = await e2e_client.post(
            f"/api/v1/approvals/{approval['approval_id']}",
            json={"decision": "approve"},
            headers=registered_user["headers"],
        )
    assert response.json()["data"]["resume_status"] == "completed", response.text

    (sent,) = stack.mail.messages
    mail = message_from_string(sent)
    assert (mail["To"], mail["Subject"]) == (DRAFT["to"], DRAFT["subject"])
    assert await _answers(conversation_id) == [FINAL_ANSWER]
    action = await _action_of(approval["approval_id"])
    assert action.status == AgentActionStatusEnum.COMPLETED
    assert TOOL_RESULT_KEY in (action.result or {})

    log = stack.gateway_log.read_text()
    assert registered_user["user_id"] in log
    assert '"verdict": "allowed"' in log
    assert len(issued) == 2  # the tool list, then the send
    listing, send = (jwt.decode(token, options={"verify_signature": False}) for token in issued)
    assert "approval" not in listing
    assert send["approval"] == {
        "id": approval["approval_id"],
        "server": "sandbox-messaging",
        "tool": "send_message",
        "arguments_hash": arguments_hash(sent_arguments(DRAFT)),
    }
    for token in issued:
        claims = jwt.decode(token, options={"verify_signature": False})
        assert (claims["sub"], claims["role"], claims["agent"], claims["policy_version"]) == (
            registered_user["user_id"],
            "member",
            "legal",
            get_policy_engine().policy.version,
        )
        for secret in (
            token,
            token.split(".")[2],
            DRAFT["to"],
            DRAFT["body"],
            arguments_hash(sent_arguments(DRAFT)),
        ):
            assert secret not in log


async def _action_of(approval_id: str) -> AgentAction:
    async with session_factory() as session:
        action = await session.scalar(
            select(AgentAction)
            .join(Approval, Approval.agent_action_id == AgentAction.id)
            .where(Approval.id == approval_id)
        )
    assert action is not None
    return action


async def _decide_at_once(
    client: AsyncClient, approval_id: str, user: dict, decisions: list[str]
) -> str:
    """Both decisions overlap. The one that was accepted; the other got a 409."""

    responses = await asyncio.gather(
        *(
            client.post(
                f"/api/v1/approvals/{approval_id}",
                json={"decision": decision},
                headers=user["headers"],
            )
            for decision in decisions
        )
    )
    assert sorted(r.status_code for r in responses) == [200, 409], [r.text for r in responses]
    return decisions[[r.status_code for r in responses].index(200)]


@pytest.mark.asyncio
async def test_two_approvals_at_once_and_a_retry_send_one_message(
    stack: Stack,
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    may_send: None,
) -> None:
    stack.mail.answer_delay_s = 0.5
    with scripted_boundaries(approve_then_final_script(), None):
        approval = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )
        approval_id = approval["approval_id"]
        await _decide_at_once(e2e_client, approval_id, registered_user, ["approve", "approve"])
        assert len(stack.mail.messages) == 1
        assert (await _action_of(approval_id)).status == AgentActionStatusEnum.COMPLETED

        again = await _resume(e2e_client, approval_id, registered_user)

    assert again.status_code == 409, again.text
    assert again.json()["error"]["code"] == "APPROVAL_RESUME_NOT_ALLOWED"
    assert len(stack.mail.messages) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("decisions", [["approve", "reject"], ["reject", "approve"]])
async def test_approve_and_reject_at_once_send_only_if_approve_won(
    stack: Stack,
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    may_send: None,
    decisions: list[str],
) -> None:
    stack.mail.answer_delay_s = 0.5
    with scripted_boundaries(approve_then_final_script(), None):
        approval = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )
        approval_id = approval["approval_id"]
        won = await _decide_at_once(e2e_client, approval_id, registered_user, decisions)

    approved = won == "approve"
    assert len(stack.mail.messages) == (1 if approved else 0)
    assert (await _action_of(approval_id)).status == (
        AgentActionStatusEnum.COMPLETED if approved else AgentActionStatusEnum.REJECTED
    )


@pytest.mark.asyncio
async def test_a_send_whose_outcome_was_never_stored_is_not_repeated(
    stack: Stack,
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    may_send: None,
) -> None:
    """The message went out, then the worker stopped before it stored the result."""

    with scripted_boundaries(approve_then_final_script(), None):
        approval = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )
        approval_id = approval["approval_id"]
        assert await _approve(e2e_client, approval_id, registered_user) == "sent"
        action = await _action_of(approval_id)
        async with session_factory() as session:
            await session.execute(
                update(AgentAction)
                .where(AgentAction.id == action.id)
                .values(
                    status=AgentActionStatusEnum.EXECUTING,
                    result={},
                    updated_at=datetime.now(UTC) - timedelta(hours=1),
                )
            )
            await session.commit()

        again = await _resume(e2e_client, approval_id, registered_user)
        forced = await _resume(e2e_client, approval_id, registered_user, force="true")

    assert again.status_code == 409, again.text
    assert again.json()["error"]["code"] == "APPROVAL_OUTCOME_UNKNOWN"
    assert forced.status_code == 422, forced.text
    assert len(stack.mail.messages) == 1


async def _approve(client: AsyncClient, approval_id: str, user: dict) -> str:
    response = await client.post(
        f"/api/v1/approvals/{approval_id}", json={"decision": "approve"}, headers=user["headers"]
    )
    assert response.status_code == 200, response.text
    return str(response.json()["data"]["send_outcome"])


async def _resume(client: AsyncClient, approval_id: str, user: dict, **params: str) -> Response:
    return await client.post(
        f"/api/v1/approvals/{approval_id}/resume", params=params, headers=user["headers"]
    )


async def _reason_on_the_card(client: AsyncClient, conversation_id: str, user: dict) -> str | None:
    response = await client.get(
        f"/api/v1/conversations/{conversation_id}/messages", headers=user["headers"]
    )
    (approval,) = (
        message["metadata"]["approval"]
        for message in response.json()["data"]["items"]
        if message["metadata"].get("approval")
    )
    return approval.get("not_sent_reason")  # left out when there is none


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reason",
    [
        "approval_missing",
        "approval_mismatch",
        "approval_token_refused",
        "approval_unavailable",
    ],
)
async def test_why_the_gateway_held_a_send_back_stays_on_the_card(
    stack: Stack,
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    may_send: None,
    audit_server: PostgresServer,
    monkeypatch: pytest.MonkeyPatch,
    reason: str,
) -> None:
    """Nothing is sent and the approval stays unused, so it sends once all is well."""

    issue = GatewayTokenIssuer.issue
    other_key = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )

    def broken(self: GatewayTokenIssuer, **claims: Any) -> str:
        approval: ApprovalClaim | None = claims["approval"]
        if approval is None:
            return issue(self, **claims)
        if reason == "approval_missing":
            claims["approval"] = None
        elif reason == "approval_mismatch":
            claims["approval"] = replace(approval, arguments_hash=arguments_hash({}))
        elif reason == "approval_token_refused":
            token = issue(self, **claims)
            return jwt.encode(
                jwt.decode(token, options={"verify_signature": False}),
                other_key,
                algorithm="ES256",
                headers={
                    name: value
                    for name, value in jwt.get_unverified_header(token).items()
                    if name != "alg"
                },
            )
        return issue(self, **claims)

    with scripted_boundaries(approve_then_final_script(), None):
        approval = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )
        approval_id = approval["approval_id"]
        with monkeypatch.context() as patched:
            patched.setattr(GatewayTokenIssuer, "issue", broken)
            if reason == "approval_unavailable":
                audit_server.pause()
            try:
                response = await e2e_client.post(
                    f"/api/v1/approvals/{approval_id}",
                    json={"decision": "approve"},
                    headers=registered_user["headers"],
                )
            finally:
                if reason == "approval_unavailable":
                    audit_server.resume()

        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert (data["send_outcome"], data["not_sent_reason"]) == ("not_sent", reason)
        assert stack.mail.messages == []
        card = await _card(e2e_client, conversation_id, registered_user)
        assert card == ("failed", "not_sent", True)
        assert await _reason_on_the_card(e2e_client, conversation_id, registered_user) == reason

        resumed = await _resume(e2e_client, approval_id, registered_user)
        assert resumed.json()["data"]["send_outcome"] == "sent", resumed.text

    assert len(stack.mail.messages) == 1
    assert await _reason_on_the_card(e2e_client, conversation_id, registered_user) is None


async def _become_admin(user: dict) -> None:
    async with session_factory() as session:
        await session.execute(update(User).where(User.id == user["user_id"]).values(role="admin"))
        await session.commit()


@pytest.mark.asyncio
async def test_an_admin_stops_sends_and_lets_them_out_again(
    stack: Stack,
    e2e_client: AsyncClient,
    registered_user: dict,
    second_registered_user: dict,
    conversation_id: str,
    may_send: None,
) -> None:
    path, admin = "/api/v1/admin/send-switches", second_registered_user

    async def switch(blocked: bool) -> Response:
        return await e2e_client.post(
            path, json={"blocked": blocked, "reason": "Incident 4711"}, headers=admin["headers"]
        )

    assert (await switch(True)).status_code == 403
    assert (await e2e_client.get(path, headers=admin["headers"])).status_code == 403
    await _become_admin(admin)
    stopped = await switch(True)
    assert stopped.json()["data"]["running"] == 0, stopped.text

    with scripted_boundaries(approve_then_final_script(), None):
        approval = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )
        approval_id = approval["approval_id"]
        assert await _approve(e2e_client, approval_id, registered_user) == "not_sent"
        assert (
            await _reason_on_the_card(e2e_client, conversation_id, registered_user)
            == "sends_blocked"
        )
        assert stack.mail.messages == []

        assert (await switch(False)).status_code == 200
        shown = (await e2e_client.get(path, headers=admin["headers"])).json()["data"]
        assert shown["blocked_by_setting"] is False
        assert shown["switches"][0]["changed_by"] == admin["user_id"]
        done = await _resume(e2e_client, approval_id, registered_user)
        assert done.json()["data"]["send_outcome"] == "sent", done.text
    assert len(stack.mail.messages) == 1

    stack.kill_gateway()
    gone = await switch(True)
    assert (gone.status_code, gone.json()["error"]["code"]) == (503, "SEND_SWITCHES_UNAVAILABLE")


async def _row(action_id: str) -> dict[str, Any]:
    async with session_factory() as session:
        action = await session.get(AgentAction, action_id)
        assert action is not None
        return {"status": action.status, "result": action.result}


@pytest.mark.asyncio
async def test_after_a_restore_nothing_is_sent_twice(
    stack: Stack,
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    may_send: None,
    audit_server: PostgresServer,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """
    The backup is from before an approved message was sent, and sends were
    allowed in it. In both databases it says that the message was not sent.
    """

    async def gateway_is(state: str) -> None:
        async with asyncio.timeout(10):
            while fastapi_app.state.mcp_gateway.status() != {"gmail": state}:
                await asyncio.sleep(0.05)

    async def restart(**changes: str) -> None:
        stack.stop_gateway()
        await gateway_is("unavailable")
        stack.gateway_env.update(changes)
        await stack.start_gateway()
        await gateway_is("ready")

    sends = SendsAfterRestore(session_factory=session_factory, conversation_ids=[conversation_id])

    async def command(*arguments: str) -> int:
        return await cancel_command(arguments, sends=sends, database="db", ask=lambda _: "db")

    url = stack.gateway_env["MCP_GATEWAY_AUDIT_DATABASE_URL"]
    live = url.rsplit("/", 1)[1]
    with scripted_boundaries(approve_then_final_script(), None):
        approval = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )
        approval_id = approval["approval_id"]
        stack.stop_gateway()
        assert await _approve(e2e_client, approval_id, registered_user) == "not_sent"
        async with session_factory() as session:
            stored = await session.get(Approval, approval_id)
            assert stored is not None
            action_id = stored.agent_action_id

        # The backup.
        old_row = await _row(action_id)
        backup = audit_server.create_database(template=live)

        # What happens after it.
        await stack.start_gateway()
        await gateway_is("ready")
        sent = await _resume(e2e_client, approval_id, registered_user)
        assert sent.json()["data"]["send_outcome"] == "sent", sent.text

        # Block, then restore.
        await restart(
            MCP_GATEWAY_BLOCK_WRITES="true",
            **{
                name: value.replace(live, backup)
                for name, value in stack.gateway_env.items()
                if name.endswith("DATABASE_URL")
            },
        )
        async with session_factory() as session:
            await session.execute(
                update(AgentAction).where(AgentAction.id == action_id).values(**old_row)
            )
            await session.commit()

        # The stored switch allows sends, and the use of the approval is gone.
        held_back = await _resume(e2e_client, approval_id, registered_user)
        assert held_back.json()["data"]["not_sent_reason"] == "sends_blocked", held_back.text
        assert len(stack.mail.messages) == 1

        # Cancel: first only shown.
        before = await _row(action_id)
        assert await command() == 0
        shown = capsys.readouterr().out
        assert approval_id in shown
        assert "Nothing was changed" in shown
        assert DRAFT["to"] not in shown
        assert await _row(action_id) == before
        assert await command("--confirm") == 1, "without a reason"
        assert await _row(action_id) == before
        assert await command("--confirm", "--reason", "Restored the backup", "--by", "ops") == 0

        # Verify, then unblock.
        assert (await sends.plan()).approved == ()
        await restart(MCP_GATEWAY_BLOCK_WRITES="false")
        retry = await _resume(e2e_client, approval_id, registered_user)
        assert (retry.status_code, retry.json()["error"]["code"]) == (
            409,
            "APPROVAL_OUTCOME_UNKNOWN",
        )
    assert len(stack.mail.messages) == 1
    assert await _card(e2e_client, conversation_id, registered_user) == ("failed", "unknown", False)


@pytest.mark.asyncio
async def test_a_card_that_waits_is_closed_after_a_restore_only_if_asked(
    stack: Stack,
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    may_send: None,
) -> None:
    """Its message may have been approved and sent after the backup."""

    sends = SendsAfterRestore(session_factory=session_factory, conversation_ids=[conversation_id])
    change = ("--confirm", "--reason", "Restored the backup", "--by", "ops")

    async def command(*arguments: str) -> int:
        return await cancel_command(arguments, sends=sends, database="db", ask=lambda _: "db")

    with scripted_boundaries(approve_then_final_script(), None):
        approval = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )
        assert await command(*change) == 0
        assert len((await sends.plan()).waiting) == 1
        assert await command(*change, "--waiting") == 0
        assert (await sends.plan()).waiting == ()
        decided = await e2e_client.post(
            f"/api/v1/approvals/{approval['approval_id']}",
            json={"decision": "approve"},
            headers=registered_user["headers"],
        )
        assert decided.status_code in (409, 410, 422), decided.text
    assert stack.mail.messages == []


@pytest.mark.asyncio
async def test_without_a_route_nothing_is_sent(
    stack: Stack,
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    may_send: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The server is there and would send; only the gateway may reach it."""

    registry = build_mcp_registry(mcp_gateway=None)
    monkeypatch.setattr(MCPServerRegistry, "client_for", registry.client_for)
    with scripted_boundaries(approve_then_final_script(), None):
        approval = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )
        outcome = await _approve(e2e_client, approval["approval_id"], registered_user)

    assert outcome == "not_sent"
    assert stack.mail.messages == []
    assert await _reason_on_the_card(e2e_client, conversation_id, registered_user) == (
        "direct_send_refused"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("lost", ["mail_server_is_slow", "gateway_dies"])
async def test_unknown_outcome_stops_the_run_and_blocks_resume(
    stack: Stack,
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    may_send: None,
    lost: str,
) -> None:
    """
    The mail server has the message, but its answer never reaches us: it
    comes after the gateway's timeout, or the gateway is gone by then. The
    script ends before FINAL, so asking the model again would fail the test.
    """

    stack.mail.answer_delay_s = 5

    async def kill_gateway_once_the_mail_is_in() -> None:
        while not stack.mail.messages:
            await asyncio.sleep(0.01)
        stack.kill_gateway()

    with scripted_boundaries(approve_then_final_script()[:1], None):
        approval = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )
        approval_id = approval["approval_id"]
        killer = (
            asyncio.create_task(kill_gateway_once_the_mail_is_in())
            if lost == "gateway_dies"
            else None
        )
        assert await _approve(e2e_client, approval_id, registered_user) == "unknown"
        if killer is not None:
            await killer

        retry = await _resume(e2e_client, approval_id, registered_user)
        assert retry.status_code == 409, retry.text
        assert retry.json()["error"]["code"] == "APPROVAL_OUTCOME_UNKNOWN"
        forced = await _resume(e2e_client, approval_id, registered_user, force="true")
        assert forced.status_code == 422, forced.text

    assert await _answers(conversation_id) == [message_for(TerminationReason.OUTCOME_UNKNOWN)]
    assert len(stack.mail.messages) == 1
    assert await _card(e2e_client, conversation_id, registered_user) == (
        "completed",
        "unknown",
        False,
    )
    if lost == "mail_server_is_slow":
        assert '"outcome": "unknown"' in stack.gateway_log.read_text()


@pytest.mark.asyncio
@pytest.mark.parametrize("noticed", [True, False], ids=["gateway_known_down", "connection_refused"])
async def test_a_send_that_was_not_sent_is_resumed_once_the_gateway_is_back(
    stack: Stack,
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    may_send: None,
    noticed: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The gateway is gone when the send is approved. The approval stays
    unused: resuming it while the gateway is still down is no error, and
    resuming it afterwards sends the approved message once.
    """

    async def gateway_is(state: str) -> None:
        async with asyncio.timeout(10):
            while fastapi_app.state.mcp_gateway.status() != {"gmail": state}:
                await asyncio.sleep(0.05)

    with scripted_boundaries(decisions := approve_then_final_script(), None):
        approval = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )
        approval_id = approval["approval_id"]
        waiting = len(decisions)
        if noticed:
            stack.stop_gateway()
            await gateway_is("unavailable")
        else:
            # The API still believes it is there, so the call itself fails.
            monkeypatch.setattr(fastapi_app.state.mcp_gateway, "check", AsyncMock())
            stack.stop_gateway()

        assert await _approve(e2e_client, approval_id, registered_user) == "not_sent"
        still_down = await _resume(e2e_client, approval_id, registered_user)
        assert still_down.status_code == 200, still_down.text
        assert still_down.json()["data"]["send_outcome"] == "not_sent"
        assert stack.mail.messages == []
        assert await _answers(conversation_id) == []
        card = await _card(e2e_client, conversation_id, registered_user)
        assert card == ("failed", "not_sent", True)
        assert len(decisions) == waiting, "the agent went on without the send"

        await stack.start_gateway()
        await gateway_is("ready")

        # Two at once: one sends, the other finds it taken or finished.
        resumed = await asyncio.gather(
            *(_resume(e2e_client, approval_id, registered_user) for _ in range(2))
        )
        assert sorted(response.status_code for response in resumed) == [200, 409]
        (done,) = (response for response in resumed if response.status_code == 200)
        assert done.json()["data"]["resume_status"] == "completed"

        again = await _resume(e2e_client, approval_id, registered_user)
        assert again.status_code == 409, again.text
        forced = await _resume(e2e_client, approval_id, registered_user, force="true")
        assert forced.status_code == 422, forced.text

    (sent,) = stack.mail.messages
    mail = message_from_string(sent)
    assert (mail["To"], mail["Subject"]) == (DRAFT["to"], DRAFT["subject"])
    assert mail.get_payload().strip() == DRAFT["body"]
    assert await _answers(conversation_id) == [FINAL_ANSWER]
    assert await _card(e2e_client, conversation_id, registered_user) == (
        "completed",
        "sent",
        False,
    )


@pytest.mark.asyncio
async def test_resume_that_broke_after_an_unknown_send_never_sends_again(
    stack: Stack,
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    may_send: None,
) -> None:
    """
    The call's outcome is stored, then resuming the graph fails. /resume is
    refused, although the conversation didn't continue. The user is told once.
    """

    stack.mail.answer_delay_s = 5
    with scripted_boundaries(approve_then_final_script()[:1], None):
        approval = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )
        approval_id = approval["approval_id"]
        with patch.object(AIOrchestrator, "resume", side_effect=RuntimeError("database gone")):
            assert await _approve(e2e_client, approval_id, registered_user) == "unknown"

        stack.mail.answer_delay_s = 0
        retry = await _resume(e2e_client, approval_id, registered_user)
        assert retry.status_code == 409, retry.text
        assert retry.json()["error"]["code"] == "APPROVAL_OUTCOME_UNKNOWN"

    assert await _answers(conversation_id) == [
        'Your email "Case 84021: signature needed" may have been sent. '
        "Please check before trying again."
    ]
    assert len(stack.mail.messages) == 1
    card = await _card(e2e_client, conversation_id, registered_user)
    assert card == ("failed", "unknown", False)


@pytest.mark.asyncio
async def test_a_send_that_answers_with_an_error_result_is_unknown(
    stack: Stack,
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    may_send: None,
) -> None:
    """The mail server takes the message, then hangs up: the tool returns isError."""

    stack.mail.hang_up_after_message = True
    with scripted_boundaries(approve_then_final_script()[:1], None):
        approval = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )
        assert await _approve(e2e_client, approval["approval_id"], registered_user) == "unknown"
        retry = await _resume(e2e_client, approval["approval_id"], registered_user)
        assert retry.status_code == 409, retry.text

    assert await _answers(conversation_id) == [message_for(TerminationReason.OUTCOME_UNKNOWN)]
    assert len(stack.mail.messages) == 1
    assert "A write answered with an error result." in stack.gateway_log.read_text()


@pytest.mark.asyncio
async def test_api_starts_and_chats_without_the_gateway_and_picks_it_up(
    stack_without_gateway: Stack,
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    may_send: None,
) -> None:
    stack = stack_without_gateway

    async def gateway_state() -> dict[str, str]:
        health = await e2e_client.get("/api/v1/health")
        assert health.status_code == 200
        assert health.json()["data"]["status"] == "healthy"
        return dict(health.json()["data"]["mcp_gateway"])

    assert await gateway_state() == {"gmail": "unavailable"}

    with scripted_boundaries([final_decision()], None):
        chat = await e2e_client.post(
            "/api/v1/chat",
            data={"conversation_id": conversation_id, "message": "What does Article 21 protect?"},
            headers=registered_user["headers"],
        )
    assert chat.status_code == 200, chat.text
    assert chat.json()["data"]["assistant_message"]["content"] == FINAL_ANSWER

    with scripted_boundaries(approve_then_final_script(), None):
        card = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )
        # Nobody knows yet whose account it would go out from: the card stays open.
        refused = await e2e_client.post(
            f"/api/v1/approvals/{card['approval_id']}",
            json={"decision": "approve"},
            headers=registered_user["headers"],
        )
        assert refused.status_code == 503, refused.text
        assert refused.json()["error"]["code"] == "CONNECTIONS_UNAVAILABLE"
        assert stack.mail.messages == []

        await stack.start_gateway()
        async with asyncio.timeout(10):
            while await gateway_state() != {"gmail": "ready"}:
                await asyncio.sleep(0.1)

        assert await _approve(e2e_client, card["approval_id"], registered_user) == "sent"
    assert len(stack.mail.messages) == 1


@pytest.mark.asyncio
async def test_a_gateway_with_another_policy_refuses_until_it_is_deployed_again(
    stack_without_gateway: Stack,
    e2e_client: AsyncClient,
    registered_user: dict,
    conversation_id: str,
    may_send: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The gateway runs from a copy of the policy package with one more word in
    it. Nothing is sent, whether or not the API has noticed; with the right
    package the approved message goes out once.
    """

    stack = stack_without_gateway
    gateway = fastapi_app.state.mcp_gateway

    async def gateway_is(state: str) -> None:
        async with asyncio.timeout(10):
            while gateway.status() != {"gmail": state}:
                await asyncio.sleep(0.05)

    package = tmp_path / "other" / "juris_authz"
    shutil.copytree(SERVICES.parent / "packages/authz/src/juris_authz", package)
    policy = package / "policy.yaml"
    policy.write_text(policy.read_text().replace("roles: [reader,", "roles: [guest, reader,", 1))
    right = stack.gateway_env["PYTHONPATH"]
    stack.gateway_env["PYTHONPATH"] = f"{package.parent}{os.pathsep}{right}"
    await stack.start_gateway()
    await gateway_is("policy_mismatch")

    with scripted_boundaries(approve_then_final_script(), None):
        approval = await start_pending_send(
            e2e_client, user=registered_user, conversation_id=conversation_id
        )
        approval_id = approval["approval_id"]
        assert await _approve(e2e_client, approval_id, registered_user) == "not_sent"

        # As if the API had not noticed: the gateway itself refuses.
        with monkeypatch.context() as patched:
            patched.setattr(gateway, "check", AsyncMock())
            patched.setitem(gateway._states, "gmail", mcp_gateway.RouteState.READY)
            resumed = await _resume(e2e_client, approval_id, registered_user)
        assert resumed.json()["data"]["send_outcome"] == "not_sent", resumed.text
        assert "Refused a call decided with another access policy." in stack.gateway_log.read_text()
        assert stack.mail.messages == []

        stack.stop_gateway()
        await gateway_is("unavailable")
        stack.gateway_env["PYTHONPATH"] = right
        await stack.start_gateway()
        await gateway_is("ready")
        done = await _resume(e2e_client, approval_id, registered_user)
        assert done.json()["data"]["send_outcome"] == "sent", done.text
    assert len(stack.mail.messages) == 1


@pytest.mark.asyncio
async def test_jwks_is_public_and_401_points_to_the_metadata(
    stack: Stack, e2e_client: AsyncClient
) -> None:
    jwks = await e2e_client.get("/api/v1/.well-known/jwks.json")
    assert jwks.status_code == 200
    assert len(jwks.json()["keys"]) == 1

    async with httpx2.AsyncClient() as client:
        refused = await client.post(f"{stack.gateway_url}/servers/sandbox-messaging/mcp")
        assert refused.status_code == 401
        assert "resource_metadata=" in refused.headers["www-authenticate"]
