"""One text form per JSON value, and its hash, to compare two sets of arguments."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any


def canonical_json(value: Mapping[str, Any]) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def call_hash(tool_name: str, arguments: Mapping[str, Any]) -> str:
    """
    Identifies one call by its tool and exact arguments. Never log it: short
    arguments can be guessed from it.
    """

    return hashlib.sha256(
        canonical_json({"tool": tool_name, "arguments": dict(arguments)}).encode()
    ).hexdigest()
