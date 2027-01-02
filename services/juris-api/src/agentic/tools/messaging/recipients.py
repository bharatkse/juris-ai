"""Who a gated message goes to. How it is named to its user: describe.py."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

# Finds the addresses in "Name <a@x.com>, b@x.com", whatever is around them.
_ADDRESS = re.compile(r"[^\s<>,;:\"'()\[\]]+@[^\s<>,;:\"'()\[\]]+")


@dataclass(frozen=True, slots=True)
class _Target:
    # The parameters that name recipients. email_send has no cc or bcc today;
    # they are here so that adding them can't be forgotten.
    fields: tuple[str, ...]


# For each tool in GATED_TOOLS.
_TARGETS = {
    "email_send": _Target(fields=("to", "cc", "bcc")),
    "slack_post": _Target(fields=("channel",)),
}


def recipients_of(tool_name: str, arguments: Mapping[str, Any]) -> frozenset[str]:
    """
    Everyone the message goes to, in a form to compare: no display names,
    spaces, upper case or order.
    """

    found: set[str] = set()
    for name in _TARGETS[tool_name].fields:
        value = arguments.get(name) or ()
        for item in (value,) if isinstance(value, str) else value:
            text = str(item).casefold()
            addresses = _ADDRESS.findall(text)
            found.update(addresses or ["".join(text.split()).lstrip("#")])
    return frozenset(found - {""})
