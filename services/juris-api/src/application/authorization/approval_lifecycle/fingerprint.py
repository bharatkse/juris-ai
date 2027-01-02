"""
Action fingerprint generation.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from core.dto.agent_action import AgentActionRequestDTO

# Part of the hash: a changed format never matches an older fingerprint.
_DRAFT_FORMAT = "draft-1"


def create_draft_fingerprint(
    *,
    approval_id: str,
    action_id: str,
    tool_name: str,
    server: str | None,
    fields: Mapping[str, Any],
    account: Mapping[str, str] | None = None,
) -> str:
    """
    Of one message as the user is shown it. ``server``: where it goes, None when
    sending isn't set up. ``account``: who it is sent as, once there is one.
    """

    serialized = json.dumps(
        [_DRAFT_FORMAT, approval_id, action_id, tool_name, server, dict(fields), account],
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(serialized.encode()).hexdigest()


def create_action_fingerprint(
    action: AgentActionRequestDTO,
) -> str:
    """
    Create a deterministic fingerprint for the exact action version.

    The fingerprint covers the fields that define the executable
    action payload and target.
    """

    payload = {
        "agent_id": action.agent_id,
        "action_type": action.action_type.value,
        "tool_name": action.tool_name,
        "target_agent_id": action.target_agent_id,
        "resource_type": action.resource_type,
        "resource_id": action.resource_id,
        "parameters": action.parameters,
        "reason": action.reason,
    }

    serialized = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")

    return hashlib.sha256(
        serialized,
    ).hexdigest()
