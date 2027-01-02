"""
What may go out through Google, and what Google must ask about it.

Google's tool takes more than we use (HTML, attachments, drafts, replies) and
requires nothing, so our own list of fields is the only check.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from mcp_gateway.errors import (
    MessageInvalidError,
    RecipientIsSenderError,
    RecipientNotAllowedError,
)
from mcp_gateway.vendors.google.oauth import PLAIN_ADDRESS

_LISTS = ("to", "cc", "bcc")
_TEXTS = ("subject", "body")

# Google shows an address with this instead of "@", and with an invisible
# character in its domain, so that it doesn't become a link.
_WIDE_AT = "\uff20"
_WORD_JOINER = "\u2060"
_TITLE = re.compile(r"Allow [^\n]{1,200} to use send_message for this recipient\?")


def check_message(arguments: dict[str, Any], *, sender: str, allowed: frozenset[str]) -> None:
    """
    Raises MessageInvalidError, RecipientNotAllowedError or
    RecipientIsSenderError. Checked again before the confirming call.
    """

    if arguments.keys() - {*_LISTS, *_TEXTS} or any(
        not isinstance(arguments.get(name), str) for name in _TEXTS
    ):
        raise MessageInvalidError
    recipients: list[str] = []
    for name in _LISTS:
        value = arguments.get(name, [])
        if not isinstance(value, list) or not all(
            isinstance(item, str) and len(item) <= 320 and PLAIN_ADDRESS.fullmatch(item)
            for item in value
        ):
            raise MessageInvalidError
        recipients += value
    # Google's question has been seen for one recipient only. With another form
    # it couldn't be compared, so such a message isn't even tried.
    if len(arguments.get("to", [])) != 1 or len(recipients) != 1:
        raise MessageInvalidError
    if not arguments["body"].strip() or _has_controls(arguments["subject"], allowed=""):
        raise MessageInvalidError
    if _has_controls(arguments["body"], allowed="\n\t"):
        raise MessageInvalidError

    permitted = {address.casefold() for address in allowed}
    if any(address.casefold() not in permitted for address in recipients):
        raise RecipientNotAllowedError
    # Google sends these without asking.
    if any(_mailbox(address) == _mailbox(sender) for address in recipients):
        raise RecipientIsSenderError


def expected_question(arguments: dict[str, Any]) -> str:
    """The whole text Google shows for this message."""

    return (
        f"To: {arguments['to'][0]}  \n\nSubject: {arguments['subject']}  \n\n"
        f"Body:  \n{arguments['body']}"
    )


def is_about(shown: str, title: str, arguments: dict[str, Any]) -> bool:
    """
    Whether Google asks about exactly this message. The whole text is compared:
    looking for the parts would miss a body that imitates them. Google's two
    changes are undone in the address only, which can hold neither itself.
    """

    first, line_end, rest = shown.partition("  \n\n")
    address = first.replace(_WIDE_AT, "@").replace(_WORD_JOINER, "")
    return _TITLE.fullmatch(title) is not None and address + line_end + rest == expected_question(
        arguments
    )


def _has_controls(text: str, *, allowed: str) -> bool:
    """Line breaks of every kind, and characters that hide or reorder text."""

    return any(
        character not in allowed and unicodedata.category(character) in {"Cc", "Zl", "Zp", "Cs"}
        for character in text
    )


def _mailbox(address: str) -> str:
    """Gmail delivers these spellings to one mailbox."""

    local, _, domain = address.casefold().partition("@")
    if domain in {"gmail.com", "googlemail.com"}:
        local, domain = local.replace(".", ""), "gmail.com"
    return f"{local.partition('+')[0]}@{domain}"
