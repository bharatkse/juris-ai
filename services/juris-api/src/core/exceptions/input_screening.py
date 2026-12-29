"""
Input and output screening exceptions (core/input_screening.py, review S6;
the output guardrail's harmful-content check).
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
    The prompt-attack classifier failed or timed out, so the message is
    refused: the input guard never fails open.
    """

    status_code = HTTP_503_SERVICE_UNAVAILABLE
    error_code = "INPUT_SCREENING_UNAVAILABLE"
    default_message = "Messages can't be checked right now. Please try again shortly."
    expose_message = True

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message, headers={"Retry-After": "30"})


class OutputScreeningUnavailableError(InfrastructureError):
    """
    The harmful-content check on the answer couldn't run: neither the hosted nor
    the local model answered the judge. The turn fails rather than return
    an unchecked answer, or a refusal that looks like a verdict.
    """

    status_code = HTTP_503_SERVICE_UNAVAILABLE
    error_code = "OUTPUT_SCREENING_UNAVAILABLE"
    default_message = "Answers can't be checked right now. Please try again shortly."
    expose_message = True

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message, headers={"Retry-After": "30"})
