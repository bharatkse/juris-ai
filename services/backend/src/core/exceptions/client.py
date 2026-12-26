"""
Client exceptions.
"""

from __future__ import annotations

from dataclasses import dataclass
from http import HTTPStatus
from typing import Any

from core.exceptions.base import AppError


@dataclass(frozen=True, slots=True)
class ProviderErrorDetail:
    """
    What a hosted LLM call's failure may record: never the provider's
    response body, which can echo the request (the user's documents) or
    part of the API key. The SDK/httpx exception is not chained either;
    this is what is kept instead, for logs and debugging.
    """

    provider: str
    model: str | None
    error_type: str
    status_code: int | None = None
    request_id: str | None = None

    def summary(self) -> str:
        status = f"HTTP {self.status_code}" if self.status_code is not None else "no response"
        request = f", request id {self.request_id}" if self.request_id else ""
        return f"{self.provider} call failed: {status} ({self.error_type}{request})"

    def log_fields(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "error_type": self.error_type,
            "status_code": self.status_code,
            "provider_request_id": self.request_id,
        }


class ClientError(AppError):
    """
    Base exception for external client failures.
    """

    status_code = HTTPStatus.INTERNAL_SERVER_ERROR
    error_code = "CLIENT_ERROR"
    default_message = "An unexpected error occurred while communicating with an external service."
    # Messages here are built from what a provider or service sent back
    # (hosts, URLs, its own error text): never shown to the client, even
    # for a 4xx such as a provider's 429 or 401. Logged server-side.
    expose_message = False
    # Set by the hosted LLM clients on every failure they map:
    # the sanitized status, error type and request id, in place of the
    # provider exception, which is never chained.
    provider_detail: ProviderErrorDetail | None = None

    def with_detail(self, detail: ProviderErrorDetail) -> ClientError:
        self.provider_detail = detail
        return self


class ClientConfigurationError(ClientError):
    """
    Client configuration is invalid.
    """

    status_code = HTTPStatus.INTERNAL_SERVER_ERROR
    error_code = "CLIENT_CONFIGURATION_ERROR"
    default_message = "The external client is not configured correctly."


class ClientAuthenticationError(ClientError):
    """
    Authentication with the external service failed.
    """

    status_code = HTTPStatus.UNAUTHORIZED
    error_code = "CLIENT_AUTHENTICATION_ERROR"
    default_message = "Failed to authenticate with the external service."


class ClientAuthorizationError(ClientError):
    """
    Authorization was denied by the external service.
    """

    status_code = HTTPStatus.FORBIDDEN
    error_code = "CLIENT_AUTHORIZATION_ERROR"
    default_message = "The external service denied the request."


class ClientRateLimitError(ClientError):
    """
    The external service rate limit has been exceeded.
    """

    status_code = HTTPStatus.TOO_MANY_REQUESTS
    error_code = "CLIENT_RATE_LIMIT_ERROR"
    default_message = "The external service rate limit has been exceeded."


class ClientTimeoutError(ClientError):
    """
    The external service did not respond in time.
    """

    status_code = HTTPStatus.GATEWAY_TIMEOUT
    error_code = "CLIENT_TIMEOUT"
    default_message = "The external service did not respond in time."


class ClientConnectionError(ClientError):
    """
    Unable to establish a connection to the external service.
    """

    status_code = HTTPStatus.BAD_GATEWAY
    error_code = "CLIENT_CONNECTION_ERROR"
    default_message = "Unable to connect to the external service."


class ClientResponseError(ClientError):
    """
    The external service returned an invalid response.
    """

    status_code = HTTPStatus.BAD_GATEWAY
    error_code = "CLIENT_RESPONSE_ERROR"
    default_message = "The external service returned an invalid response."


class ClientProviderError(ClientError):
    """
    The external service returned an unexpected error.
    """

    status_code = HTTPStatus.BAD_GATEWAY
    error_code = "CLIENT_PROVIDER_ERROR"
    default_message = "The external service returned an unexpected error."


class ClientRequestTooLargeError(ClientProviderError):
    """
    The provider rejected the request because it exceeds the token cap.

    ``requested`` and ``limit`` are parsed from the provider message when
    it includes them (a 413 for a token cap). Both stay None when it doesn't.
    """

    status_code = HTTPStatus.REQUEST_ENTITY_TOO_LARGE
    error_code = "CLIENT_REQUEST_TOO_LARGE"
    default_message = "The request is larger than the model provider allows."

    def __init__(
        self,
        *,
        requested: int | None = None,
        limit: int | None = None,
        message: str | None = None,
    ) -> None:
        self.requested = requested
        self.limit = limit
        super().__init__(message=message or self.default_message)


class ClientRedirectError(ClientProviderError):
    """
    A hosted provider answered with a redirect to another scheme, host or
    port. It was not followed: neither the API key nor the prompt was sent
    there. Not worth a retry. ``host`` is the target's, never its whole URL.
    """

    default_message = "The external service redirected to another host."

    def __init__(self, *, provider: str, host: str) -> None:
        super().__init__(
            message=f"Provider '{provider}' redirected to another address (host {host}); "
            "not followed."
        )
        self.host = host


class ClientServiceUnavailableError(ClientProviderError):
    """
    The external service failed on its side (HTTP 5xx).

    A ClientProviderError, so existing handling is unchanged; separate so
    callers can tell a provider outage from a request the provider
    rejected (4xx) or a response that couldn't be used.
    """

    status_code = HTTPStatus.BAD_GATEWAY
    error_code = "CLIENT_SERVICE_UNAVAILABLE"
    default_message = "The external service is temporarily unavailable."


class ClientInvalidResponseError(ClientProviderError):
    """
    The provider answered, but the output can't be used: an empty
    completion, or structured output that doesn't match the requested
    schema.

    A ClientProviderError, so existing handling is unchanged; separate
    because it is the one provider failure worth retrying at the agent
    level. The model's output varies from call to call, while transient
    errors (429, 5xx, timeouts, connection) are already retried by the
    provider SDK and then failed over (FailoverLLMClient).
    """

    status_code = HTTPStatus.BAD_GATEWAY
    error_code = "CLIENT_INVALID_RESPONSE"
    default_message = "The external service returned an unusable response."


class ClientOutputTruncatedError(ClientProviderError):
    """
    The model stopped at the request's output cap (finish_reason "length")
    and its structured output is cut off mid-JSON, or there is no answer at
    all: hidden reasoning used the whole cap.

    Not a ClientInvalidResponseError on purpose: that one is retried at the
    agent level because the model's output varies from call to call, but
    the same request under the same cap is cut off again, and each attempt
    costs the whole generation time (36 s for 2048 tokens on a hosted model,
    2026-12-16).
    """

    status_code = HTTPStatus.BAD_GATEWAY
    error_code = "CLIENT_OUTPUT_TRUNCATED"
    default_message = "The model's answer was cut off at its output limit."
