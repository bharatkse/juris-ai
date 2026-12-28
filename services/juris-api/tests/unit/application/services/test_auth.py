"""
Unit tests for AuthenticationService.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from application.services.auth import AuthenticationService
from tests.unit.factories.user import UserFactory


@pytest.mark.asyncio
async def test_authenticate_returns_user_for_valid_credentials(
    authentication_service: AuthenticationService,
    mock_user_repository: MagicMock,
    mock_password_service: MagicMock,
) -> None:
    """
    It should return the user when credentials are valid.
    """

    user = UserFactory.build(
        is_active=True,
    )

    mock_user_repository.get_by_email.return_value = user
    mock_password_service.verify.return_value = True

    result = await authentication_service.authenticate(
        email=user.email,
        password="correct-password",
    )

    assert result is user

    mock_user_repository.get_by_email.assert_awaited_once_with(
        user.email,
    )

    mock_password_service.verify.assert_called_once_with(
        "correct-password",
        user.password_hash,
    )


@pytest.mark.asyncio
async def test_authenticate_raises_when_user_does_not_exist(
    authentication_service: AuthenticationService,
    mock_user_repository: MagicMock,
    mock_password_service: MagicMock,
) -> None:
    """
    It should reject authentication when the user does not exist.
    """

    mock_user_repository.get_by_email.return_value = None

    with pytest.raises(
        ValueError,
        match="Invalid email or password",
    ):
        await authentication_service.authenticate(
            email="unknown@example.com",
            password="password",
        )

    mock_password_service.verify.assert_not_called()


@pytest.mark.asyncio
async def test_authenticate_raises_for_invalid_password(
    authentication_service: AuthenticationService,
    mock_user_repository: MagicMock,
    mock_password_service: MagicMock,
) -> None:
    """
    It should reject authentication when the password is invalid.
    """

    user = UserFactory.build(
        is_active=True,
    )

    mock_user_repository.get_by_email.return_value = user
    mock_password_service.verify.return_value = False

    with pytest.raises(
        ValueError,
        match="Invalid email or password",
    ):
        await authentication_service.authenticate(
            email=user.email,
            password="wrong-password",
        )

    mock_password_service.verify.assert_called_once_with(
        "wrong-password",
        user.password_hash,
    )


@pytest.mark.asyncio
async def test_authenticate_raises_for_inactive_user(
    authentication_service: AuthenticationService,
    mock_user_repository: MagicMock,
    mock_password_service: MagicMock,
) -> None:
    """
    It should reject authentication for an inactive user.
    """

    user = UserFactory.build(
        is_active=False,
    )

    mock_user_repository.get_by_email.return_value = user
    mock_password_service.verify.return_value = True

    with pytest.raises(
        PermissionError,
        match="User account is inactive",
    ):
        await authentication_service.authenticate(
            email=user.email,
            password="correct-password",
        )

    mock_password_service.verify.assert_called_once_with(
        "correct-password",
        user.password_hash,
    )


@pytest.mark.asyncio
async def test_authenticate_raises_when_password_verification_fails(
    authentication_service: AuthenticationService,
    mock_user_repository: MagicMock,
    mock_password_service: MagicMock,
) -> None:
    """
    It should convert unexpected password verification failures
    into an authentication error.
    """

    user = UserFactory.build(
        is_active=True,
    )

    mock_user_repository.get_by_email.return_value = user
    mock_password_service.verify.side_effect = RuntimeError(
        "password backend unavailable",
    )

    with pytest.raises(
        ValueError,
        match="Unable to authenticate user",
    ):
        await authentication_service.authenticate(
            email=user.email,
            password="password",
        )

    mock_password_service.verify.assert_called_once_with(
        "password",
        user.password_hash,
    )
