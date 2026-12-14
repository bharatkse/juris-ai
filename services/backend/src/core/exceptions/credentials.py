"""
Provider API credential errors (core/credentials.py).

Neither error carries the key, its ciphertext or the decryption error's
text: only the provider, and for a decrypt failure the key version.
"""

from __future__ import annotations

from core.constants import ERROR_LLM_CREDENTIAL_MISSING, HTTP_503_SERVICE_UNAVAILABLE
from core.exceptions.client import ClientConfigurationError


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

    def __init__(self, *, provider: str, key_version: int) -> None:
        self.key_version = key_version
        super().__init__(provider=provider)


class CredentialStorageConfigError(Exception):
    """
    Startup check failed: stored credentials can't be read with the
    configured master keys. Not an AppError: it stops startup and never
    reaches a request.
    """
