"""
Provider API credential errors (core/credentials.py).

Neither error carries the key, its ciphertext or the decryption error's
text: only the provider, and for a decrypt failure the key version.
"""

from __future__ import annotations

from typing import Literal

from core.constants import (
    ERROR_CREDENTIAL_TRANSPORT_KEY_INVALID,
    ERROR_LLM_CREDENTIAL_IN_USE,
    ERROR_LLM_CREDENTIAL_INVALID,
    ERROR_LLM_CREDENTIAL_MISSING,
    ERROR_LLM_CREDENTIAL_NOT_FOUND,
    ERROR_LLM_CREDENTIAL_STORAGE_UNCONFIGURED,
    ERROR_LLM_CREDENTIAL_VERSION_CONFLICT,
    ERROR_LLM_PROVIDER_INVALID,
    HTTP_422_UNPROCESSABLE_ENTITY,
    HTTP_503_SERVICE_UNAVAILABLE,
)
from core.exceptions.base import AppError
from core.exceptions.client import ClientConfigurationError
from core.exceptions.httpx import ConflictError, NotFoundError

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
    default_message = (
        "The model provider has no API key configured. An administrator needs to set one."
    )
    expose_message = True

    def __init__(self, *, provider: str, message: str | None = None) -> None:
        self.provider = provider
        super().__init__(message=message or self.default_message, details={"provider": provider})


class CredentialDecryptError(LLMCredentialMissingError):
    """
    The stored key couldn't be decrypted: tampered, written for another
    provider, or encrypted under a master key version that isn't
    configured. Same code and client-facing path as a missing key; the
    store logs it at error level and counts it
    (juris_ai_llm_credential_decrypt_failures_total).
    """

    def __init__(self, *, provider: str, key_version: int, own_key: bool = False) -> None:
        self.key_version = key_version
        # The user's own key (an internal call then retries on the global one).
        self.own_key = own_key
        super().__init__(provider=provider)


class CredentialStorageConfigError(Exception):
    """
    Startup check failed: stored credentials can't be read with the
    configured master keys. Not an AppError: it stops startup and never
    reaches a request.
    """


class CredentialTransportKeyError(AppError):
    """
    A key sent from the admin UI can't be accepted as sent: the transport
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


class LLMCredentialVersionConflictError(ConflictError):
    """The write's expected version is stale: someone changed the key first."""

    def __init__(self, *, provider: str, expected: int, current: int) -> None:
        super().__init__(
            message=(f"The {provider} key changed since it was read. Reload and try again."),
            error_code=ERROR_LLM_CREDENTIAL_VERSION_CONFLICT,
        )
        self.details = {
            "provider": provider,
            "expected_version": expected,
            "current_version": current,
        }


class LLMCredentialNotFoundError(NotFoundError):
    """No stored key to revoke for that user and provider."""

    def __init__(self, *, provider: str) -> None:
        super().__init__(
            message=f"No stored {provider} key for that user.",
            error_code=ERROR_LLM_CREDENTIAL_NOT_FOUND,
        )


class LLMCredentialInUseError(ConflictError):
    """
    Removing the key would leave a provider in use (an LLM role, the
    judges, the planner's failover) with no key at all: no env fallback.
    """

    def __init__(self, *, provider: str) -> None:
        super().__init__(
            message=(
                f"The {provider} key is in use and there is no fallback key. "
                "Move the models that use it to another provider first."
            ),
            error_code=ERROR_LLM_CREDENTIAL_IN_USE,
        )
        self.details = {"provider": provider}


class LLMCredentialStorageUnconfiguredError(AppError):
    """
    Setting keys from the admin UI needs the storage master key and the
    transport key; this deployment lacks one or both.
    """

    status_code = HTTP_503_SERVICE_UNAVAILABLE
    error_code = ERROR_LLM_CREDENTIAL_STORAGE_UNCONFIGURED
    expose_message = True

    def __init__(self) -> None:
        super().__init__(
            "API keys can't be set here: this deployment has no key encryption configured."
        )
