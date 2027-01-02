"""
Runs the steps in order and logs one line per call, refused ones included.

Order: authenticate (HTTP layer) -> record -> authorize -> match a write's
approval -> check the tool's definition -> check the send switches and claim the approval
-> call the server -> release the approval if nothing was sent -> record the outcome.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from mcp.types import CallToolResult, ListToolsResult

from mcp_gateway.audit.recorder import Call, Caller, Recorder
from mcp_gateway.audit.records import COMPLETED
from mcp_gateway.errors import (
    GatewayError,
    NotAuthorizedError,
    Outcome,
    OutcomeUnknownError,
    UnknownServerError,
    UnknownToolError,
)
from mcp_gateway.pipeline.approve import approval_for
from mcp_gateway.pipeline.authorize import Authorizer
from mcp_gateway.pipeline.context import Principal
from mcp_gateway.pipeline.proxy import Proxy
from mcp_gateway.registry.loader import ServerRegistry
from mcp_gateway.registry.models import ServerEntry, ToolAccess, ToolEntry
from mcp_gateway.sends.store import ApprovalStore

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
    ) -> None:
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
        if entry.vendor is not None:
            return ListToolsResult(tools=[])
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

            if server_entry.vendor is not None:
                # Its calls need the user's own account.
                raise NotAuthorizedError

            approval = (
                approval_for(
                    principal=principal, server=server_entry, tool=tool_entry, arguments=arguments
                )
                if write
                else None
            )
            await self._proxy.check(server=server_entry, tool=tool_entry)
            if approval is not None:
                await self._approvals.claim(
                    server=server_entry.name,
                    tool=tool_entry.name,
                    approval_id=approval.id,
                    token_id=principal.token_id,
                    call_id=call.id,
                )
                claimed = True

            outcome = (Outcome.UNKNOWN if write else Outcome.FAILED).value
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
            if claimed:
                # Only "not sent" is certain enough for the approval to be used again.
                await self._approvals.finish(
                    token_id=principal.token_id, sent=outcome != Outcome.NOT_SENT.value
                )
            fields["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
            try:
                head = await self._recorder.finished(
                    call,
                    outcome=outcome,
                    reason=fields["reason"],
                    rule=fields["rule"],
                    latency_ms=round(fields["latency_ms"]),
                    result=answer if write else None,
                )
                # Kept outside the database, this shows if the end of the
                # chain is cut off. Absent when the record had to wait.
                fields.update(
                    audit_sequence=head.sequence if head else None,
                    audit_mac=head.mac.hex() if head else None,
                )
            finally:
                logger.info("mcp_tool_call", extra={"fields": fields})

    def _find(self, server: str, tool: str) -> tuple[ServerEntry | None, ToolEntry | None]:
        try:
            entry = self._registry.server(server)
        except UnknownServerError:
            return None, None
        try:
            return entry, self._registry.tool(server, tool)
        except UnknownToolError:
            return entry, None


def caller_of(principal: Principal) -> Caller:
    return Caller(
        user_id=principal.user_id,
        role=principal.role,
        agent=principal.agent,
        token_id=principal.token_id,
    )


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
}
