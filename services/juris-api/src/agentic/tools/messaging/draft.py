"""
What a gated message consists of: which server it goes to, and whether a draft
still fits its tool's rules. For the person who approves it.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from pydantic import ValidationError

from agentic.tools.base import ToolParams
from agentic.tools.messaging.email import GMAIL_SERVER_NAME, EmailSendParams
from agentic.tools.messaging.slack import SLACK_SERVER_NAME, SlackPostParams

# For each tool in GATED_TOOLS.
_MESSAGES: dict[str, tuple[str, type[ToolParams]]] = {
    "email_send": (GMAIL_SERVER_NAME, EmailSendParams),
    "slack_post": (SLACK_SERVER_NAME, SlackPostParams),
}


_ADDRESSES = frozenset({"to", "cc", "bcc"})


def not_prepared_text(tool_name: str, fields: Collection[str]) -> str:
    """For the user, when the agent never got the draft right: which part was wrong."""

    if tool_name == "email_send" and _ADDRESSES & set(fields):
        return (
            "I couldn't prepare the email because an address wasn't valid. Nothing was sent. "
            "Please give me just the address, without a name."
        )
    return (
        "I couldn't prepare the message because part of it wasn't valid. Nothing was sent. "
        "Please tell me again who it is for and what it should say."
    )


def server_of(tool_name: str) -> str | None:
    """Our name of the server the tool sends through. None: not a message."""

    found = _MESSAGES.get(tool_name)
    return found[0] if found is not None else None


def invalid_fields(tool_name: str, parameters: Mapping[str, Any]) -> tuple[str, ...]:
    """
    The fields the tool would refuse. Names only: a value is message text. A
    name that isn't one of the tool's own is "other".
    """

    _, params = _MESSAGES[tool_name]
    try:
        params.model_validate(dict(parameters))
    except ValidationError as exc:
        names = {str(error["loc"][0]) for error in exc.errors(include_input=False) if error["loc"]}
        return tuple(sorted({name if name in params.model_fields else "other" for name in names}))
    return ()
