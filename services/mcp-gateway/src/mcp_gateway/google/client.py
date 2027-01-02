"""
Google's MCP server on the wire: one POST per request, in the one protocol
version it was tested with. Not the SDK's client, which asks the server for its
versions first (a request that counts) and reads a question as a result.

What an answer means is decided here. Whatever Google doesn't document as
"nothing was sent" is unknown.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import httpx2
from mcp.types import Tool

from mcp_gateway.errors import UpstreamUnavailableError
from mcp_gateway.upstream.egress import EgressDeniedError

logger = logging.getLogger(__name__)

PROTOCOL = "2026-07-28"
CHOICE = "approval_choice"
ALLOW_ONCE = "ALLOW_ONCE"
DENY_ONCE = "DENY_ONCE"
_BLOCKED_BY_GOOGLE = -32021
_DECLINED = "Action canceled. The user declined the confirmation request."
_ADMIN = "Action could not be completed. Your administrator has blocked third-party agents"


class Meaning(StrEnum):
    SENT = "sent"
    # Google asks the user. It has not run the tool.
    ASKED = "asked"
    # Documented refusals: it has not run the tool and won't.
    DECLINED = "user_declined"
    ADMIN_BLOCKED = "google_admin_blocked"
    BLOCKED = "google_blocked"
    # It may have been sent.
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True, repr=False)
class Question:
    title: str
    text: str
    # Google's own, for the confirming call only.
    state: str


@dataclass(frozen=True, slots=True, repr=False)
class Answer:
    meaning: Meaning
    question: Question | None = None
    # As it came, for support (details.py). Never logged or passed on.
    raw: str = ""


class GoogleMcpClient:
    def __init__(
        self,
        *,
        url: str,
        connect_timeout_s: float,
        call_timeout_s: float,
        transport_factory: Callable[[], httpx2.AsyncBaseTransport],
    ) -> None:
        self._url = url
        self._timeout = httpx2.Timeout(call_timeout_s, connect=connect_timeout_s)
        # With the egress guard.
        self._transport_factory = transport_factory

    async def list_tools(self, token: str) -> list[Tool]:
        """UpstreamUnavailableError for anything but the complete list."""

        try:
            status, text = await self._post(token, "tools/list", {})
            result = json.loads(text)["result"]
            # One page was seen. With more, each would be a request to count.
            if status != 200 or result.get("nextCursor"):
                raise UpstreamUnavailableError
            return [Tool.model_validate(tool) for tool in result["tools"]]
        except Exception as exc:
            _log("tools/list", exc)
            raise UpstreamUnavailableError from None

    async def send(
        self, token: str, tool: str, arguments: dict[str, Any], *, allowed: Question | None = None
    ) -> Answer:
        """
        One call; with ``allowed``, the one that carries the user's "Allow
        once". UpstreamUnavailableError only if it never left.
        """

        params: dict[str, Any] = {"name": tool, "arguments": arguments}
        if allowed is not None:
            params |= {
                "requestState": allowed.state,
                "inputResponses": {CHOICE: {"action": "accept", "content": {CHOICE: ALLOW_ONCE}}},
            }
        try:
            status, text = await self._post(token, "tools/call", params)
        except (
            EgressDeniedError,
            httpx2.ConnectError,
            httpx2.ConnectTimeout,
            httpx2.PoolTimeout,
        ) as exc:
            _log("tools/call", exc)
            raise UpstreamUnavailableError from None
        except Exception as exc:
            _log("tools/call", exc)
            return Answer(Meaning.UNKNOWN)
        answer = read_answer(status, text)
        if answer.meaning not in (Meaning.SENT, Meaning.ASKED):
            logger.warning(
                "google_send_answer",
                extra={"fields": {"status": status, "meaning": answer.meaning.value}},
            )
        return answer

    async def _post(self, token: str, method: str, params: dict[str, Any]) -> tuple[int, str]:
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            # Refusals are recognised by Google's English text.
            "Accept-Language": "en-US",
            "MCP-Protocol-Version": PROTOCOL,
            "Mcp-Method": method,
        }
        if "name" in params:
            headers["Mcp-Name"] = params["name"]
        meta = {
            "io.modelcontextprotocol/protocolVersion": PROTOCOL,
            "io.modelcontextprotocol/clientInfo": {"name": "juris-mcp-gateway", "version": "1"},
            "io.modelcontextprotocol/clientCapabilities": {"elicitation": {"form": {}}},
        }
        async with httpx2.AsyncClient(
            transport=self._transport_factory(),
            timeout=self._timeout,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            response = await client.post(
                self._url,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": method,
                    "params": {**params, "_meta": meta},
                },
                headers=headers,
            )
            return response.status_code, response.text


def read_answer(status: int, text: str) -> Answer:
    def means(meaning: Meaning, question: Question | None = None) -> Answer:
        return Answer(meaning, question, text)

    try:
        body = json.loads(text)
    except ValueError:
        return means(Meaning.UNKNOWN)
    if not isinstance(body, dict) or body.get("id") != 1:
        return means(Meaning.UNKNOWN)
    error, result = body.get("error"), body.get("result")
    if isinstance(error, dict) and "result" not in body:
        code = error.get("code")
        return means(Meaning.BLOCKED if code == _BLOCKED_BY_GOOGLE else Meaning.UNKNOWN)
    if status != 200 or not isinstance(result, dict) or "error" in body:
        return means(Meaning.UNKNOWN)

    kind = result.get("resultType")
    if kind == "input_required":
        # Google pauses before it runs the tool, whatever the question is.
        return means(Meaning.ASKED, _question(result))
    if kind != "complete":
        return means(Meaning.UNKNOWN)
    if result.get("isError", False) is not False:
        return means(_refusal(result))
    message = result.get("structuredContent")
    message_id = message.get("id") if isinstance(message, dict) else None
    sent = isinstance(message_id, str) and bool(message_id)
    return means(Meaning.SENT if sent else Meaning.UNKNOWN)


def _question(result: dict[str, Any]) -> Question | None:
    """None if it isn't the one question we know."""

    try:
        ((key, request),) = result["inputRequests"].items()
        params = request["params"]
        ((name, choice),) = params["requestedSchema"]["properties"].items()
        found = Question(
            title=choice["title"], text=params["message"], state=result["requestState"]
        )
        if (
            (key, name, request["method"], params["mode"])
            == (CHOICE, CHOICE, "elicitation/create", "form")
            and {ALLOW_ONCE, DENY_ONCE} <= set(choice["enum"])
            and all(
                isinstance(part, str) and part for part in (found.title, found.text, found.state)
            )
        ):
            return found
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    return None


def _refusal(result: dict[str, Any]) -> Meaning:
    """Google's reason code if there is one, else its exact documented text."""

    try:
        details = result["_meta"]["google.com/error"]["details"]
        reasons = {item["reason"] for item in details if "reason" in item}
    except (KeyError, TypeError):
        reasons = set()
    if reasons:
        return {
            frozenset({"UserDeniedAction"}): Meaning.DECLINED,
            frozenset({"AdminPolicyBlock"}): Meaning.ADMIN_BLOCKED,
        }.get(frozenset(reasons), Meaning.UNKNOWN)
    try:
        (content,) = result["content"]
        text = content["text"]
        if text == _DECLINED:
            return Meaning.DECLINED
        if text.startswith(_ADMIN):
            return Meaning.ADMIN_BLOCKED
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    return Meaning.UNKNOWN


def _log(operation: str, exc: Exception) -> None:
    logger.warning(
        "google_call_failed",
        extra={"fields": {"operation": operation, "error_type": type(exc).__name__}},
    )
