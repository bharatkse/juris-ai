"""
Client exceptions.
"""

from __future__ import annotations

from http import HTTPStatus

from core.exceptions.base import AppError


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
    it includes them (Groq 413 TPM). Both stay None when it doesn't.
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
