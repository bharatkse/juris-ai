"""
Approval-related exceptions.
"""

from __future__ import annotations

from core.constants import (
    ERROR_FORBIDDEN,
    HTTP_403_FORBIDDEN,
    HTTP_404_NOT_FOUND,
    HTTP_409_CONFLICT,
    HTTP_410_GONE,
    HTTP_422_UNPROCESSABLE_ENTITY,
)
from core.exceptions.base import AIError


class ApprovalError(AIError):
    """
    Base exception for approval-related failures.
    """


class ApprovalNotFoundError(ApprovalError):
    """
    Raised when an approval request cannot be found.
    """

    status_code = HTTP_404_NOT_FOUND
    error_code = "APPROVAL_NOT_FOUND"


class ApprovalForbiddenError(ApprovalError):
    """
    Raised when an authenticated user acts on an approval they don't own.

    Only the user who requested an approval may decide it.
    """

    status_code = HTTP_403_FORBIDDEN
    error_code = ERROR_FORBIDDEN


class ApprovalExpiredError(ApprovalError):
    """
    Raised when an approval request has expired.
    """

    status_code = HTTP_410_GONE
    error_code = "APPROVAL_EXPIRED"


class ApprovalNotActionableError(ApprovalError):
    """
    Raised when an approval is not in a state that accepts
    the requested lifecycle transition (it has already been decided).
    """

    status_code = HTTP_409_CONFLICT
    error_code = "APPROVAL_ALREADY_DECIDED"


class ApprovalDraftChangedError(ApprovalError):
    """
    Raised when a decision is for another message than the approval's as it is
    now. Nothing is decided and nothing is sent.
    """

    status_code = HTTP_409_CONFLICT
    error_code = "APPROVAL_DRAFT_CHANGED"


class ApprovalDraftInvalidError(ApprovalError):
    """
    Raised when the message, with the user's edit, breaks its tool's rules.
    Nothing is decided, so it can be corrected. ``details`` names the fields.
    """

    status_code = HTTP_422_UNPROCESSABLE_ENTITY
    error_code = "APPROVAL_DRAFT_INVALID"


class ApprovalConnectionRequiredError(ApprovalError):
    """
    Raised when a message that goes out from the user's own account is approved
    without one connected. Nothing is decided.
    """

    status_code = HTTP_409_CONFLICT
    error_code = "APPROVAL_CONNECTION_REQUIRED"


class ApprovalNotWaitingForConfirmationError(ApprovalError):
    """Raised when the user answers a question that isn't open (any more)."""

    status_code = HTTP_409_CONFLICT
    error_code = "APPROVAL_NOTHING_TO_CONFIRM"


class ApprovalRenewalNotAllowedError(ApprovalError):
    """
    Raised when a new approval is asked for a message that isn't proven unsent,
    or that the old approval can still send.
    """

    status_code = HTTP_409_CONFLICT
    error_code = "APPROVAL_RENEWAL_NOT_ALLOWED"


class ApprovalValidationError(ApprovalError):
    """
    Raised when an approval cannot be validated for execution.
    """


class ApprovalResumeNotAllowedError(ApprovalError):
    """
    Raised when a resume is retried for an approval that is not decided,
    or whose resume already finished.
    """

    status_code = HTTP_409_CONFLICT
    error_code = "APPROVAL_RESUME_NOT_ALLOWED"


class ApprovalResumeInProgressError(ApprovalError):
    """
    Raised when another request is resuming the approval, or may still be
    sending its message.
    """

    status_code = HTTP_409_CONFLICT
    error_code = "APPROVAL_RESUME_IN_PROGRESS"


class ApprovalOutcomeUnknownError(ApprovalError):
    """
    Raised when the approved message may already have been sent. Nothing
    overrides this: the user checks, and asks again if it didn't arrive.
    """

    status_code = HTTP_409_CONFLICT
    error_code = "APPROVAL_OUTCOME_UNKNOWN"


class ApprovalConversationDeletedError(ApprovalError):
    """
    Raised when an approval is decided or resumed after its conversation was
    deleted. Nothing is decided and nothing is sent.
    """

    status_code = HTTP_409_CONFLICT
    error_code = "APPROVAL_CONVERSATION_DELETED"


class ApprovalSendExpiredError(ApprovalError):
    """
    Raised when an approved message was never sent and was approved longer
    ago than HITL_SEND_WINDOW_HOURS.
    """

    status_code = HTTP_409_CONFLICT
    error_code = "APPROVAL_SEND_EXPIRED"
