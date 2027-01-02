"""
Global exception handlers.

What a client sees of an error is built in one place, public_error(),
shared with the /chat/stream `error` event: the error code, the request ID
(also sent as X-Request-ID) and a message.

The message is the error's own only when it is written for the client:
a 4xx error, or a 5xx error class with expose_message = True; never an
error relayed from an upstream provider (ClientError, expose_message =
False). Otherwise it is a generic message for the status, without
details. With DEBUG off, a message or detail that would show a URL, host,
IP address, env var name, file path or exception text is replaced the
same way (looks_internal()). The full error is always logged
server-side.

FastAPI's HTTPException and request-validation errors go through the same
path, so every error response has the same envelope and a code.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from adapters.observability.error_text import error_text
from adapters.observability.logger import get_logger
from api.utilities.api_response import ApiResponse
from config.settings import get_settings
from core.constants import (
    ERROR_BAD_REQUEST,
    ERROR_CONFLICT,
    ERROR_FORBIDDEN,
    ERROR_INTERNAL_SERVER_ERROR,
    ERROR_METHOD_NOT_ALLOWED,
    ERROR_NOT_FOUND,
    ERROR_RATE_LIMIT_EXCEEDED,
    ERROR_UNAUTHORIZED,
    ERROR_VALIDATION,
    HTTP_422_UNPROCESSABLE_ENTITY,
    HTTP_500_INTERNAL_SERVER_ERROR,
)
from core.exceptions.base import AppError
from core.models.response import ErrorDetailModel, MetadataModel

logger = get_logger(__name__)

GENERIC_ERROR_MESSAGE = "An unexpected error occurred. Please try again later."

# Generic messages by 4xx status, for an error whose own message isn't
# shown. Every 5xx gets GENERIC_ERROR_MESSAGE.
GENERIC_MESSAGES: dict[int, str] = {
    400: "The request could not be completed.",
    401: "Please sign in to continue.",
    403: "You do not have permission to do that.",
    404: "The requested item was not found.",
    405: "That action is not allowed here.",
    409: "That conflicts with the current state. Refresh and try again.",
    410: "That is no longer available.",
    413: "The request is too large.",
    422: "Some of the submitted values are invalid.",
    429: "Too many requests. Wait and try again.",
}

INVALID_VALUE_MESSAGE = "Invalid value."

# Error codes for HTTPException statuses (no AppError behind them).
_STATUS_ERROR_CODES: dict[int, str] = {
    400: ERROR_BAD_REQUEST,
    401: ERROR_UNAUTHORIZED,
    403: ERROR_FORBIDDEN,
    404: ERROR_NOT_FOUND,
    405: ERROR_METHOD_NOT_ALLOWED,
    409: ERROR_CONFLICT,
    422: ERROR_VALIDATION,
    429: ERROR_RATE_LIMIT_EXCEEDED,
}

# What a client-facing message must not contain with DEBUG off. The
# env-var and exception-name patterns are case-sensitive by nature; the
# rest ignore case.
_ENV_NAME = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")
_EXCEPTION_NAME = re.compile(r"\b[A-Z]\w*(?:Error|Exception)\b")
_CASE_INSENSITIVE_PATTERNS = re.compile(
    "|".join(
        (
            r"[a-z][a-z0-9+.-]*://",
            r"\b(?:localhost|[a-z][\w-]*(?:\.[\w-]+)*):\d{2,5}\b",
            r"\b\d{1,3}(?:\.\d{1,3}){3}\b",
            r"(?:^|[\s'\"(=])(?:~|\.{1,2})?/[\w.-]+/",
            r"\.env\b|\.py\b",
            r"Traceback \(most recent call last\)",
        )
    ),
    re.IGNORECASE,
)


def looks_internal(text: str, *, env_names: bool = True) -> bool:
    """
    Whether client-facing text would show a URL, host, IP address, file
    path, exception text or (with `env_names`) an ENV_VAR-style name.

    Details pass `env_names=False`: their labels are UPPER_SNAKE by design
    (rule names such as `heuristic:ROLE_REASSIGNMENT`, codes).
    """

    if _CASE_INSENSITIVE_PATTERNS.search(text) or _EXCEPTION_NAME.search(text):
        return True
    return env_names and bool(_ENV_NAME.search(text))


def _debug() -> bool:
    return bool(get_settings().app.DEBUG)


def _shows_message(exc: AppError) -> bool:
    if exc.expose_message is not None:
        return exc.expose_message
    return exc.status_code < 500


def _generic_message(status_code: int) -> str:
    if status_code >= 500:
        return GENERIC_ERROR_MESSAGE
    return GENERIC_MESSAGES.get(status_code, GENERIC_MESSAGES[400])


def _details_text(value: Any) -> list[str]:
    """Every string inside error details, keys included."""

    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [
            text
            for key, item in value.items()
            for text in (*_details_text(key), *_details_text(item))
        ]
    if isinstance(value, list | tuple | set):
        return [text for item in value for text in _details_text(item)]
    return []


def public_error(
    exc: BaseException,
    *,
    request_id: str | None,
    debug: bool | None = None,
) -> ErrorDetailModel:
    """
    The part of an error a client may see.

    `debug` defaults to the DEBUG setting; with it on, a message written
    for the client is shown even if it looks internal.
    """

    debug = _debug() if debug is None else debug

    if isinstance(exc, AppError):
        # DEBUG on also shows a 4xx error's message that is never shown
        # otherwise (a provider's), to help development.
        shown = _shows_message(exc) or (debug and exc.status_code < 500)
        if shown and not debug:
            shown = not looks_internal(exc.message) and not any(
                looks_internal(text, env_names=False) for text in _details_text(exc.details)
            )
        if shown:
            return ErrorDetailModel(
                code=exc.error_code,
                message=exc.message,
                details=exc.details,
                request_id=request_id,
            )
        return ErrorDetailModel(
            code=exc.error_code,
            message=_generic_message(int(exc.status_code)),
            request_id=request_id,
        )

    return ErrorDetailModel(
        code=ERROR_INTERNAL_SERVER_ERROR,
        message=GENERIC_ERROR_MESSAGE,
        request_id=request_id,
    )


def _request_id(request: Request) -> str | None:
    context = getattr(request.state, "context", None)
    return str(getattr(context, "request_id", None) or "") or None


def _error_response(
    *,
    error: ErrorDetailModel,
    status_code: int,
    headers: dict[str, str] | None = None,
) -> ApiResponse:
    # The request-context middleware sets X-Request-ID on normal responses,
    # but an unhandled exception's response is built outside it.
    if error.request_id:
        headers = {**(headers or {}), "X-Request-ID": error.request_id}

    return ApiResponse(
        success=False,
        status_code=status_code,
        error=error,
        metadata=MetadataModel(request_id=error.request_id),
        headers=headers,
    )


def app_exception_handler(
    request: Request,
    exc: Exception,
) -> ApiResponse:
    """
    Handle expected application errors.

    Registered for AppError only; typed `Exception` because that is
    the handler signature Starlette accepts.
    """

    if not isinstance(exc, AppError):
        return unhandled_exception_handler(request, exc)

    logger.warning(
        "Application error.",
        extra={
            "error_code": exc.error_code,
            "status_code": exc.status_code,
            "error": error_text(exc),
        },
    )

    return _error_response(
        error=public_error(exc, request_id=_request_id(request)),
        status_code=exc.status_code,
        headers=exc.headers,
    )


def http_exception_handler(
    request: Request,
    exc: Exception,
) -> ApiResponse:
    """
    Handle FastAPI/Starlette HTTPException (auth, unknown paths, methods).

    Its `detail` is treated like an AppError message of the same status,
    so a 5xx detail, or one that looks internal, isn't shown.
    """

    if not isinstance(exc, StarletteHTTPException):
        return unhandled_exception_handler(request, exc)

    status_code = exc.status_code
    detail = exc.detail if isinstance(exc.detail, str) and exc.detail.strip() else None
    logger.warning(
        "HTTP error.",
        extra={"status_code": status_code},
    )
    error = AppError(
        detail or _generic_message(status_code),
        status_code=status_code,
        error_code=_STATUS_ERROR_CODES.get(
            status_code,
            ERROR_INTERNAL_SERVER_ERROR if status_code >= 500 else ERROR_BAD_REQUEST,
        ),
    )
    return _error_response(
        error=public_error(error, request_id=_request_id(request)),
        status_code=status_code,
        headers=dict(exc.headers) if exc.headers else None,
    )


_LOCATIONS = frozenset({"body", "query", "path", "header", "cookie"})


def _field_path(loc: Sequence[Any]) -> str:
    parts = [str(part) for part in loc]
    if parts and parts[0] in _LOCATIONS:
        parts = parts[1:]
    return ".".join(parts) or "request"


def validation_exception_handler(
    request: Request,
    exc: Exception,
) -> ApiResponse:
    """
    Handle request-validation failures (FastAPI's 422).

    The response names each invalid field with its message, in
    `details.fields`; never the submitted values, which FastAPI's default
    response echoed back.
    """

    if not isinstance(exc, RequestValidationError):
        return unhandled_exception_handler(request, exc)

    debug = _debug()
    fields: dict[str, list[str]] = {}
    for issue in exc.errors():
        message = str(issue.get("msg") or INVALID_VALUE_MESSAGE)
        if not debug and looks_internal(message):
            message = INVALID_VALUE_MESSAGE
        fields.setdefault(_field_path(issue.get("loc", ())), []).append(message)

    logger.warning(
        "Request validation failed.",
        extra={"status_code": HTTP_422_UNPROCESSABLE_ENTITY, "fields": sorted(fields)},
    )
    return _error_response(
        error=ErrorDetailModel(
            code=ERROR_VALIDATION,
            message=GENERIC_MESSAGES[422],
            details={"fields": fields},
            request_id=_request_id(request),
        ),
        status_code=HTTP_422_UNPROCESSABLE_ENTITY,
    )


def unhandled_exception_handler(
    request: Request,
    exc: Exception,
) -> ApiResponse:
    """
    Handle unexpected exceptions.
    """

    logger.exception(
        "Unhandled application exception.",
    )

    return _error_response(
        error=public_error(exc, request_id=_request_id(request)),
        status_code=HTTP_500_INTERNAL_SERVER_ERROR,
    )


def register_exception_handlers(
    app: FastAPI,
) -> None:
    """
    Register global exception handlers.
    """

    app.add_exception_handler(
        AppError,
        app_exception_handler,
    )

    app.add_exception_handler(
        StarletteHTTPException,
        http_exception_handler,
    )

    app.add_exception_handler(
        RequestValidationError,
        validation_exception_handler,
    )

    app.add_exception_handler(
        Exception,
        unhandled_exception_handler,
    )
