"""
Runtime settings (system_settings) errors.
"""

from __future__ import annotations

from core.constants import (
    ERROR_SETTINGS_INVALID_VALUE,
    ERROR_SETTINGS_KEY_LOCKED,
    ERROR_SETTINGS_KEY_NOT_FOUND,
    ERROR_SETTINGS_RATE_LIMITED,
    ERROR_SETTINGS_VERSION_CONFLICT,
    HTTP_422_UNPROCESSABLE_ENTITY,
    HTTP_429_TOO_MANY_REQUESTS,
)
from core.exceptions.base import AppError
from core.exceptions.httpx import ConflictError, NotFoundError


class SettingNotFoundError(NotFoundError):
    """The key is not in the settings registry (config/runtime_settings.py)."""

    def __init__(self, *, key: str) -> None:
        super().__init__(
            message=f"Unknown setting {key!r}.",
            error_code=ERROR_SETTINGS_KEY_NOT_FOUND,
        )


class SettingValidationError(AppError):
    """A value, or the combination it would produce, is invalid. Nothing changed."""

    status_code = HTTP_422_UNPROCESSABLE_ENTITY
    error_code = ERROR_SETTINGS_INVALID_VALUE

    def __init__(self, *, key: str, message: str) -> None:
        self.key = key
        super().__init__(message, details={"key": key})


class SettingVersionConflictError(ConflictError):
    """The write's expected version is stale: someone changed the key first."""

    def __init__(self, *, key: str, expected: int, current: int) -> None:
        super().__init__(
            message=(
                f"Setting {key!r} changed since it was read (version {current}, "
                f"expected {expected}). Reload and try again."
            ),
            error_code=ERROR_SETTINGS_VERSION_CONFLICT,
        )
        self.details = {"key": key, "expected_version": expected, "current_version": current}


class SettingLockedError(ConflictError):
    """The key is pinned by RUNTIME_SETTINGS_LOCKED; the database can't override it."""

    def __init__(self, *, key: str) -> None:
        super().__init__(
            message=(
                f"Setting {key!r} is locked by the deployment (RUNTIME_SETTINGS_LOCKED) "
                "and can't be changed here."
            ),
            error_code=ERROR_SETTINGS_KEY_LOCKED,
        )
        self.details = {"key": key}


class SettingWriteRateLimitedError(AppError):
    """Too many settings writes by one admin in a short window."""

    status_code = HTTP_429_TOO_MANY_REQUESTS
    error_code = ERROR_SETTINGS_RATE_LIMITED
    expose_message = True

    def __init__(self, *, retry_after_seconds: int) -> None:
        super().__init__(
            f"Too many settings changes. Try again in {retry_after_seconds} seconds.",
            headers={"Retry-After": str(retry_after_seconds)},
        )
