"""
Runs the steps in order and logs one line per call, refused ones included.

Order: authenticate (HTTP layer) -> record -> authorize -> match a write's
approval -> check the tool's definition -> check the send switches and claim the approval
-> call the server -> release the approval if nothing was sent -> record the outcome.

A server of an integration (vendors/) has its own checks between the approval and the
claim, and may answer with a question: then the claim waits, and
answer_question() makes the second call once the user has allowed it.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from mcp.types import CallToolResult, ListToolsResult
from sqlalchemy.ext.asyncio import AsyncConnection

from mcp_gateway.audit.recorder import Call, Caller, Recorder
from mcp_gateway.audit.records import COMPLETED
from mcp_gateway.connections.integration import Draft, Integration, Integrations
from mcp_gateway.errors import (
    ApprovalMismatchError,
    GatewayError,
    NotAuthorizedError,
    Outcome,
    OutcomeUnknownError,
    UnknownServerError,
    UnknownToolError,
)
from mcp_gateway.pipeline.approve import approval_for
from mcp_gateway.pipeline.authorize import Authorizer
from mcp_gateway.pipeline.context import Approval, Principal
from mcp_gateway.pipeline.proxy import Proxy
from mcp_gateway.registry.loader import ServerRegistry
from mcp_gateway.registry.models import ServerEntry, ToolAccess, ToolEntry
from mcp_gateway.registry.schema_hash import pinned_definition
from mcp_gateway.sends.store import ApprovalStore, Step
from mcp_gateway.sends.tables import CONFIRMING, OPEN, RELEASED, USED, WAITING

logger = logging.getLogger(__name__)

# In ``_meta`` of a listed tool: "read" or "write", from our registry.
ACCESS_META_KEY = "juris-ai/access"


class PipelineRunner:
    def __init__(
        self,
        *,
        registry: ServerRegistry,
        authorizer: Authorizer,
        proxy: Proxy,
        recorder: Recorder,
        approvals: ApprovalStore,
        integrations: Integrations,
    ) -> None:
        self._integrations = integrations
        self._approvals = approvals
        self._recorder = recorder
        self._registry = registry
        self._authorizer = authorizer
        self._proxy = proxy

    async def list_tools(self, *, principal: Principal, server: str) -> ListToolsResult:
        """
        Only tools this user could call now: authorized and not quarantined.
        Each says whether we count it as a read or a write, so a caller that
        loses its connection to us knows if the call may have changed anything.
        """

        entry = self._registry.server(server)
        if entry.integration is not None:
            # Asking costs a request and needs a user's token.
            integration = self._integrations.of_server(entry.name)
            known = integration.calls.known_tools() if integration is not None else {}
            verified = {name: pinned_definition(tool) for name, tool in known.items()}
        else:
            verified = await self._proxy.tools(entry)
        return ListToolsResult(
            tools=[
                verified[tool.name].model_copy(
                    update={"meta": {ACCESS_META_KEY: tool.access.value}}
                )
                for tool in entry.tools
                if tool.name in verified
                and self._authorizer.authorize(principal=principal, server=entry, tool=tool).allowed
            ]
        )

    async def call_tool(
        self, *, principal: Principal, server: str, tool: str, arguments: dict[str, Any]
    ) -> CallToolResult:
        """
        Recorded before anything is decided and again with its outcome. A
        write that can't be recorded isn't made; once it is made, the caller
        gets its true outcome, recorded or not.
        """

        started = time.perf_counter()
        server_entry, tool_entry = self._find(server, tool)
        write = tool_entry is not None and tool_entry.access is not ToolAccess.READ
        call = Call(
            caller=caller_of(principal),
            # Names are logged and stored readable only if they are in the
            # registry: anything else is whatever the caller typed.
            server=server_entry.name if server_entry else None,
            tool=tool_entry.name if tool_entry else None,
            write=write,
        )
        fields: dict[str, Any] = {
            "call_id": call.id,
            "user_id": principal.user_id,
            "role": principal.role,
            "agent": principal.agent,
            "token_id": principal.token_id,
            "approval_id": principal.approval.id if principal.approval else None,
            "server": call.server,
            "tool": call.tool,
            "verdict": "error",
            "reason": "internal_error",
            # Absent on success and when we crashed (nobody can say).
            "outcome": None,
            # The policy rule that decided, and the conditions it has that
            # only the API can check.
            "rule": None,
            "not_evaluated": [],
        }
        # For the record, which always says something: from the moment the
        # server may have seen a write until its answer, "unknown".
        outcome = Outcome.NOT_SENT.value
        answer: CallToolResult | None = None
        claimed = False
        # Both or neither: for a server of an integration.
        integration: Integration | None = None
        draft: Draft | None = None

        try:
            await self._recorder.received(
                call,
                server=server,
                tool=tool,
                arguments=arguments,
                recipients=tool_entry.recipients if tool_entry else (),
            )
            if server_entry is None:
                raise UnknownServerError
            if tool_entry is None:
                raise UnknownToolError

            decision = self._authorizer.authorize(
                principal=principal, server=server_entry, tool=tool_entry
            )
            fields.update(rule=decision.rule_id, not_evaluated=list(decision.unevaluated))
            if not decision.allowed:
                fields.update(verdict="denied", reason=decision.reason)
                raise NotAuthorizedError

            approval = (
                approval_for(
                    principal=principal, server=server_entry, tool=tool_entry, arguments=arguments
                )
                if write
                else None
            )
            if server_entry.integration is not None:
                # Every registered tool of such a server writes (loader.py).
                assert approval is not None
                integration = self._integrations.of_server(server_entry.name)
                draft = await self._prepared(
                    integration, principal, approval, call, tool_entry, arguments
                )
            else:
                await self._proxy.check(server=server_entry, tool=tool_entry)
            if approval is not None:
                try:
                    await self._approvals.claim(
                        server=server_entry.name,
                        tool=tool_entry.name,
                        approval_id=approval.id,
                        token_id=principal.token_id,
                        call_id=call.id,
                        also=_while_connected(integration, draft),
                    )
                except GatewayError:
                    if draft is not None and integration is not None:
                        await integration.calls.drop(draft)
                    raise
                claimed = True

            outcome = (Outcome.UNKNOWN if write else Outcome.FAILED).value
            if draft is not None and integration is not None:
                assert approval is not None and approval.account is not None
                result = await integration.calls.call(
                    draft, tool=tool_entry, account=approval.account
                )
            else:
                result = await self._proxy.call(
                    server=server_entry, tool=tool_entry, arguments=arguments
                )
            outcome, answer = COMPLETED, result
            fields.update(verdict="allowed", reason="tool_error" if result.is_error else "ok")
            return result

        except NotAuthorizedError as exc:
            fields["outcome"] = exc.outcome.value
            raise
        except GatewayError as exc:
            outcome = exc.outcome.value
            answer = exc.answer if isinstance(exc, OutcomeUnknownError) else None
            fields.update(
                outcome=outcome, verdict=_VERDICTS.get(exc.reason, "error"), reason=exc.reason
            )
            raise
        except asyncio.CancelledError:
            fields.update(outcome=outcome, reason="caller_gone")
            raise
        finally:
            # A claim that waits for the user is neither. With an integration, "used"
            # means sent; while nobody can say, the claim stays as it is.
            if claimed and not (
                outcome == Outcome.NEEDS_CONFIRMATION.value
                or (draft is not None and outcome == Outcome.UNKNOWN.value)
            ):
                # Only "not sent" is certain enough for the approval to be used again.
                await self._approvals.finish(
                    token_id=principal.token_id, sent=outcome != Outcome.NOT_SENT.value
                )
            fields["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
            try:
                head = await self._recorder.finished(
                    call,
                    outcome=_RECORDED_AS.get(outcome, outcome),
                    reason=fields["reason"],
                    rule=fields["rule"],
                    latency_ms=round(fields["latency_ms"]),
                    # A vendor's data must be erasable, and the audit never is.
                    result=answer if write and draft is None else None,
                )
                # Kept outside the database, this shows if the end of the
                # chain is cut off. Absent when the record had to wait.
                fields.update(
                    audit_sequence=head.sequence if head else None,
                    audit_mac=head.mac.hex() if head else None,
                )
            finally:
                logger.info("mcp_tool_call", extra={"fields": fields})

    async def _prepared(
        self,
        integration: Integration | None,
        principal: Principal,
        approval: Approval,
        call: Call,
        tool: ToolEntry,
        arguments: dict[str, Any],
    ) -> Draft:
        if integration is None:
            raise NotAuthorizedError
        if approval.connection is None or approval.account is None:
            raise ApprovalMismatchError
        return await integration.calls.prepare(
            user_id=principal.user_id,
            agent=principal.agent,
            tool=tool,
            arguments=arguments,
            approval_id=approval.id,
            connection_id=approval.connection,
            account=approval.account,
            token_id=principal.token_id,
            call_id=call.id,
        )

    # --- A vendor's question --------------------------------------------------

    async def outcome_of(self, approval_id: str) -> str | None:
        """
        What is certain about a call through an integration that has no open
        question (any more). None: it was never claimed.
        """

        state = await self._approvals.outcome(approval_id)
        return None if state is None else _OUTCOME_OF_STATE[state]

    async def answer_question(
        self, caller: Caller, *, approval_id: str, allow: bool
    ) -> dict[str, Any]:
        """
        The user's answer: "not_sent" for no, and for yes what became of the
        one confirming call. While a check fails before that call, the question
        stays open and the outcome stays "needs_confirmation".
        """

        found = await self._integrations.question(approval_id=approval_id, user_id=caller.user_id)
        if found is None:
            return {"outcome": await self.outcome_of(approval_id), "reason": "no_question"}
        integration, question = found
        calls = integration.calls

        started = time.perf_counter()
        server = self._registry.server(question.server)
        tool = self._registry.tool(question.server, question.tool)
        call = Call(
            caller=Caller(
                user_id=caller.user_id,
                role=caller.role,
                agent=question.agent,
                token_id=caller.token_id,
            ),
            server=server.name,
            tool=tool.name,
            write=True,
        )
        rule: str | None = None
        outcome, reason = Outcome.NOT_SENT.value, "internal_error"
        retry_at: str | None = None
        confirming = False
        try:
            await self._recorder.received(
                call,
                server=server.name,
                tool=tool.name,
                arguments=question.arguments,
                recipients=tool.recipients,
            )
            if not allow:
                await calls.decline(question)
                reason = "user_declined"
                return {"outcome": outcome, "reason": reason}

            decision = self._authorizer.authorize(
                principal=Principal(
                    user_id=caller.user_id,
                    role=caller.role or "",
                    agent=question.agent,
                    issuer="",
                    token_id=caller.token_id or "",
                ),
                server=server,
                tool=tool,
            )
            rule = decision.rule_id
            if not decision.allowed:
                raise NotAuthorizedError
            draft = await calls.prepare_answer(question, tool=tool, call_id=call.id)

            async def take(connection: AsyncConnection) -> None:
                await calls.take_question(connection, draft)

            await self._approvals.confirm(
                server=server.name, tool=tool.name, token_id=question.token_id, also=take
            )
            confirming, outcome = True, Outcome.UNKNOWN.value
            await calls.confirm(draft, tool=tool)
            outcome, reason = COMPLETED, "ok"
            return {"outcome": "sent", "reason": reason}
        except GatewayError as exc:
            outcome, reason = exc.outcome.value, exc.reason
            if confirming:
                return dict(exc.data())
            # Nothing was sent by this request. What the claim says now is the
            # truth: it may still wait, or another request may have taken it.
            retry_at = exc.data().get("retry_at")
            outcome = Outcome.NOT_SENT.value
            left = await self.outcome_of(approval_id)
            return {"outcome": left, "reason": reason, "retry_at": retry_at}
        except asyncio.CancelledError:
            reason = "caller_gone"
            raise
        finally:
            if confirming and outcome != Outcome.UNKNOWN.value:
                await self._approvals.finish(token_id=question.token_id, sent=outcome == COMPLETED)
            latency_ms = round((time.perf_counter() - started) * 1000)
            await self._recorder.finished(
                call, outcome=outcome, reason=reason, rule=rule, latency_ms=latency_ms, result=None
            )
            logger.info(
                "vendor_question_answered",
                extra={
                    "fields": {
                        "call_id": call.id,
                        "user_id": caller.user_id,
                        "integration": integration.name,
                        "approval_id": approval_id,
                        "allow": allow,
                        "outcome": outcome,
                        "reason": reason,
                        "latency_ms": latency_ms,
                    }
                },
            )

    def _find(self, server: str, tool: str) -> tuple[ServerEntry | None, ToolEntry | None]:
        try:
            entry = self._registry.server(server)
        except UnknownServerError:
            return None, None
        try:
            return entry, self._registry.tool(server, tool)
        except UnknownToolError:
            return entry, None


def _while_connected(integration: Integration | None, draft: Draft | None) -> Step | None:
    if integration is None or draft is None:
        return None
    calls = integration.calls

    async def check(connection: AsyncConnection) -> None:
        await calls.still_connected(connection, draft)

    return check


def caller_of(principal: Principal) -> Caller:
    return Caller(
        user_id=principal.user_id,
        role=principal.role,
        agent=principal.agent,
        token_id=principal.token_id,
    )


# The audit's column is shorter than the word callers get.
_RECORDED_AS = {Outcome.NEEDS_CONFIRMATION.value: "asked"}

_OUTCOME_OF_STATE = {
    USED: "sent",
    RELEASED: Outcome.NOT_SENT.value,
    # Its question is gone or too old, so it can't be allowed any more.
    WAITING: Outcome.NEEDS_CONFIRMATION.value,
    OPEN: Outcome.UNKNOWN.value,
    CONFIRMING: Outcome.UNKNOWN.value,
}

_VERDICTS = {
    "unknown_server": "denied",
    "unknown_tool": "denied",
    "tool_quarantined": "denied",
    "content_too_large": "denied",
    "approval_missing": "denied",
    "approval_mismatch": "denied",
    "approval_used": "denied",
    "sends_blocked": "denied",
    "outcome_unknown": "outcome_unknown",
    "needs_confirmation": "asked",
    "connection_ended": "denied",
    "connection_changed": "denied",
    "message_invalid": "denied",
    "recipient_not_allowed": "denied",
    "recipient_is_sender": "denied",
    "vendor_day_limit": "denied",
}
