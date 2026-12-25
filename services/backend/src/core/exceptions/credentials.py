"""
Provider API credential errors (core/credentials.py).

No error carries the key, its ciphertext or the decryption error's text:
only the provider. The user model errors (core/llm_models.py) are here too.
"""

from __future__ import annotations

from typing import Literal

from core.constants import (
    ERROR_CREDENTIAL_TRANSPORT_KEY_INVALID,
    ERROR_LLM_CREDENTIAL_INVALID,
    ERROR_LLM_CREDENTIAL_MISSING,
    ERROR_LLM_KEY_ENTRY_DISABLED,
    ERROR_LLM_MODEL_NOT_FOUND,
    ERROR_LLM_MODEL_NOT_SELECTABLE,
    ERROR_LLM_PROVIDER_INVALID,
    HTTP_422_UNPROCESSABLE_ENTITY,
    HTTP_503_SERVICE_UNAVAILABLE,
)
from core.exceptions.base import AppError
from core.exceptions.client import ClientConfigurationError
from core.exceptions.httpx import NotFoundError

# Why a key sent from the admin UI was refused (CredentialTransportKeyError).
TransportRejectReason = Literal[
    "unknown_kid", "undecryptable", "malformed", "wrong_provider", "expired"
]

_TRANSPORT_MESSAGES: dict[TransportRejectReason, str] = {
    "unknown_kid": "The encryption key used is no longer accepted. Reload and try again.",
    "undecryptable": "The key could not be decrypted. Reload and try again.",
    "malformed": "The key was not sent in the expected form. Reload and try again.",
    "wrong_provider": "The key was encrypted for another provider.",
    "expired": "The key was encrypted too long ago. Try again.",
}


class LLMCredentialMissingError(ClientConfigurationError):
    """
    No API key for the provider: none stored and no env var.

    A ClientError, so a chat turn handles it like any provider failure
    (the agent runtime answers with its provider-unavailable sentence;
    the planner fails over). Raised before any request is sent.
    """

    status_code = HTTP_503_SERVICE_UNAVAILABLE
    error_code = ERROR_LLM_CREDENTIAL_MISSING
    default_message = "The model provider has no API key configured. Add one in Settings, Models."
    expose_message = True

    def __init__(self, *, provider: str, message: str | None = None) -> None:
        self.provider = provider
        super().__init__(message=message or self.default_message, details={"provider": provider})


class CredentialDecryptError(LLMCredentialMissingError):
    """
    The stored key couldn't be opened: the app secret changed since it was
    stored, or the row was tampered with or moved to another provider. Same
    code and client-facing path as a missing key; the provider shows
    key_invalid until the key is entered again.
    """


class CredentialTransportKeyError(AppError):
    """
    A key sent from the UI can't be accepted as sent: the transport
    key id is unknown or retired, the ciphertext doesn't decrypt, or the
    sealed payload is malformed, names another provider, or is older than
    its time limit (core.credentials.TRANSPORT_MAX_AGE_SECONDS). ``reason``
    says which, so the browser knows to fetch the key again; nothing about
    the ciphertext is returned.
    """

    status_code = HTTP_422_UNPROCESSABLE_ENTITY
    error_code = ERROR_CREDENTIAL_TRANSPORT_KEY_INVALID

    def __init__(self, *, reason: TransportRejectReason) -> None:
        self.reason = reason
        super().__init__(_TRANSPORT_MESSAGES[reason], details={"reason": reason})


class LLMCredentialValueError(AppError):
    """The decrypted key is empty, too long, or has characters no API key has."""

    status_code = HTTP_422_UNPROCESSABLE_ENTITY
    error_code = ERROR_LLM_CREDENTIAL_INVALID

    def __init__(self) -> None:
        super().__init__(
            "That doesn't look like an API key: it must be 8 to 256 characters, " "with no spaces."
        )


class LLMProviderInvalidError(AppError):
    """The path names no provider, or one that takes no API key (local)."""

    status_code = HTTP_422_UNPROCESSABLE_ENTITY
    error_code = ERROR_LLM_PROVIDER_INVALID

    def __init__(self, *, provider: str) -> None:
        super().__init__(
            f"{provider!r} is not a provider that takes an API key.",
            details={"provider": provider[:32]},
        )


class LLMKeyEntryDisabledError(AppError):
    """
    The provider's key is server-side only (LLMProviderInfo.key_entry
    False, e.g. Anthropic: ANTHROPIC_API_KEY): it can't be stored from the UI.
    """

    status_code = HTTP_422_UNPROCESSABLE_ENTITY
    error_code = ERROR_LLM_KEY_ENTRY_DISABLED

    def __init__(self, *, provider: str) -> None:
        super().__init__(
            f"{provider!r} takes its API key from the server's environment only.",
            details={"provider": provider[:32]},
        )


class LLMModelNotFoundError(NotFoundError):
    """No such global model (llm_provider_models)."""

    def __init__(self) -> None:
        super().__init__(message="There is no such model.", error_code=ERROR_LLM_MODEL_NOT_FOUND)


class LLMModelNotSelectableError(AppError):
    """A role can only use a ready model (its check passed)."""

    status_code = HTTP_422_UNPROCESSABLE_ENTITY
    error_code = ERROR_LLM_MODEL_NOT_SELECTABLE

    def __init__(self, *, status: str) -> None:
        super().__init__("That model isn't ready to use.", details={"status": status})
