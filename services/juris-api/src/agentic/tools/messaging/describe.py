"""
How a gated message is named to its user, and to the model in later turns.

An email is named by its subject, which is untrusted: the model wrote it from
what it read, and the user may have edited it. It is made one short line without
active Markdown, HTML or links, and personal data is redacted from it as it is
from an answer.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from adapters.observability.logger import get_logger

logger = get_logger(__name__)

SENT_SENTENCE = "Your {message} was sent."
MAY_BE_SENT_SENTENCE = "Your {message} may have been sent. Please check before trying again."

MAX_SUBJECT_CHARS = 80
# What is looked at: redaction runs a language model over it.
_MAX_READ_CHARS = 500

# Without a subject there is only the kind of message to go by. A Slack post
# never has one, and its channel can look like a person's name: it is its card.
_WITHOUT_SUBJECT = {
    "email_send": "email",
    "slack_post": "Slack message on the approval card above",
}

_SPACE = re.compile(r"\s+")
# Emphasis, code, links, HTML, strikethrough, tables and escapes.
_MARKUP = re.compile(r"[`*_~<>\[\]|\\]")
# What a Markdown renderer turns into a link by itself, and the start of an HTML
# entity, which can stand for any of these characters.
_LINK_START = re.compile(
    r"(?:\b[a-z][a-z0-9+.-]*:)?//|\bwww\.|\b(?:mailto|xmpp):|&(?=#?\w+;)", re.IGNORECASE
)

Redact = Callable[..., Awaitable[str]]


def _plain(text: str) -> str:
    """One line of ``text`` that a Markdown renderer shows as it is."""

    text = unicodedata.normalize("NFKC", text[:_MAX_READ_CHARS])
    # Invisible characters (Cf: zero-width, text direction) would also hide a
    # number from redaction.
    text = "".join(
        " " if unicodedata.category(char) in ("Cc", "Zl", "Zp") else char
        for char in text
        if unicodedata.category(char) not in ("Cf", "Cs", "Co", "Cn")
    )
    text = _MARKUP.sub("", text).replace('"', "'")
    while (shorter := _LINK_START.sub("", text)) != text:
        text = shorter
    return _SPACE.sub(" ", text).strip()


class MessageDescriber:
    """
    Names a message in words. ``redact`` is the output guardrail's
    (OutputGuardrailService.redact_pii); without it no subject is shown.
    """

    def __init__(self, redact: Redact | None = None) -> None:
        self._redact = redact

    async def __call__(self, tool_name: str, arguments: Mapping[str, Any]) -> str:
        """For the user's own conversation only: it can quote the subject."""

        kind = _WITHOUT_SUBJECT[tool_name]
        subject = await self._subject(arguments) if tool_name == "email_send" else ""
        return f'{kind} "{subject}"' if subject else kind

    async def _subject(self, arguments: Mapping[str, Any]) -> str:
        subject = _plain(str(arguments.get("subject") or ""))
        if not subject or self._redact is None:
            return ""
        try:
            subject = await self._redact(content=subject)
        except Exception as exc:
            # Not the exception itself: it may quote the text.
            logger.warning(
                "A subject could not be redacted; naming the message without it.",
                extra={"operation": "describe_message", "error_type": type(exc).__name__},
            )
            return ""
        # An address that redaction left would become a mail link.
        subject = subject.replace("@", " at ")
        if len(subject) > MAX_SUBJECT_CHARS:
            subject = subject[: MAX_SUBJECT_CHARS - 1].rstrip() + "…"
        return subject
