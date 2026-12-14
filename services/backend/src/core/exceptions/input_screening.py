"""
Input screening exceptions (core/input_screening.py, review S6).
"""

from __future__ import annotations

from core.constants import HTTP_422_UNPROCESSABLE_ENTITY, HTTP_503_SERVICE_UNAVAILABLE
from core.exceptions.base import DomainError, InfrastructureError


class InputRejectedError(DomainError):
    """
    The user's message looks like a prompt attack, so no model sees it.

    The message is deliberately generic: it names neither the rule nor
    the text that matched, so it can't be used to tune an attack.
    """

    status_code = HTTP_422_UNPROCESSABLE_ENTITY
    error_code = "INPUT_REJECTED"
    default_message = (
        "This message can't be processed because it looks like an attempt to "
        "change the assistant's instructions. Please rephrase your question."
    )


class InputScreeningUnavailableError(InfrastructureError):
    """
    The prompt-attack classifier failed or timed out and
    INPUT_GUARD_FAIL_MODE is "closed", so the message is refused.
    """

    status_code = HTTP_503_SERVICE_UNAVAILABLE
    error_code = "INPUT_SCREENING_UNAVAILABLE"
    default_message = "Messages can't be checked right now. Please try again shortly."
    expose_message = True

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message, headers={"Retry-After": "30"})
