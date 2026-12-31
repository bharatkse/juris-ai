"""Step 3: a write needs a person's approval for exactly this call."""

from __future__ import annotations

import hmac
from typing import Any

from juris_crypto import arguments_hash

from mcp_gateway.errors import ApprovalMismatchError, ApprovalMissingError
from mcp_gateway.pipeline.context import Approval, Principal
from mcp_gateway.registry.models import ServerEntry, ToolEntry


def approval_for(
    *, principal: Principal, server: ServerEntry, tool: ToolEntry, arguments: dict[str, Any]
) -> Approval:
    """
    The approval in the caller's token, which its user gave. Raises
    ApprovalMissingError, or ApprovalMismatchError if it is for another call.
    """

    approval = principal.approval
    if approval is None:
        raise ApprovalMissingError
    if (
        approval.server != server.name
        or approval.tool != tool.name
        or not hmac.compare_digest(approval.arguments_hash, arguments_hash(arguments))
    ):
        raise ApprovalMismatchError
    return approval
