"""
User memory exceptions.
"""

from __future__ import annotations

from core.constants import HTTP_409_CONFLICT, HTTP_422_UNPROCESSABLE_ENTITY
from core.exceptions.base import DomainError
from core.exceptions.domain import ConflictError, DomainValidationError


class InvalidUserMemoryContentError(DomainValidationError):
    """
    Raised when proposed memory content is empty or too long to be a
    single atomic fact.
    """

    status_code = HTTP_422_UNPROCESSABLE_ENTITY
    error_code = "MEMORY_CONTENT_INVALID"
    default_message = "Memory content is not a valid single fact."


class UserMemoryLimitExceededError(ConflictError):
    """
    Raised when a user already holds the maximum number of memories.
    """

    error_code = "MEMORY_LIMIT_REACHED"
    default_message = "Memory limit reached."


class MemoryDisabledError(DomainError):
    """
    Raised when a user adds or edits a memory while long-term memory is
    off for them. Deleting is always allowed.
    """

    status_code = HTTP_409_CONFLICT
    error_code = "MEMORY_DISABLED"
    default_message = "Memory is off. Turn it on in the memory settings to add or edit memories."


class MemoryContentRejectedError(DomainError):
    """
    Raised when the memory content guard rejects a user-written memory
    (identifiers, contact details, or a person or organization name).
    ``details["reasons"]`` carries category labels only, never the text.
    """

    status_code = HTTP_422_UNPROCESSABLE_ENTITY
    error_code = "MEMORY_CONTENT_REJECTED"
    default_message = (
        "This memory can't be saved: it looks like it contains an identifier, "
        "contact details or a person's or organization's name."
    )


MEMORY_INSTRUCTION_REJECTED_MESSAGE = (
    "This memory can't be saved: it reads as an instruction to the assistant. "
    "Save facts about yourself or your work instead, such as your role, "
    "jurisdiction or preferred answer style."
)


class MemoryDuplicateError(DomainError):
    """
    Raised when an edit would give a memory the same text as another of
    the user's active memories.
    """

    status_code = HTTP_409_CONFLICT
    error_code = "MEMORY_DUPLICATE"
    default_message = "You already have a memory with this text."
