"""
Token usage report exceptions.
"""

from core.constants import ERROR_TOKEN_USAGE_QUERY_NOT_FOUND
from core.exceptions.httpx import NotFoundError


class TokenUsageQueryNotFoundError(NotFoundError):
    """No LLM call is recorded for this query (request id)."""

    def __init__(self, *, request_id: str) -> None:
        super().__init__(
            message=f"No LLM calls are recorded for query {request_id}.",
            error_code=ERROR_TOKEN_USAGE_QUERY_NOT_FOUND,
        )
