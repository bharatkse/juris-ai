"""
Authentication API routes.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm

from adapters.persistence.sqlalchemy.models.user import User
from api.dependencies.auth import get_authentication_service, get_current_user
from api.schemas.auth import (
    LoginResponse,
    LogoutRequest,
    LogoutResponse,
    RefreshTokenRequest,
)
from api.utilities.api_response import ApiResponse
from application.services.auth import AuthenticationService, TokenPair
from core.models.response import ApiResponseModel

logger = logging.getLogger(__name__)


router = APIRouter(
    prefix="/auth",
    tags=["Authentication"],
)


@router.post(
    "/login",
    response_model=LoginResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate user",
    description=("Authenticate a user using email and password " "and issue a JWT access token."),
)
async def login(
    form_data: OAuth2PasswordRequestForm = Depends(),
    service: AuthenticationService = Depends(
        get_authentication_service,
    ),
) -> LoginResponse:
    """
    Authenticate a user and return an access token.
    """

    logger.debug(
        "Authentication attempt for user=%s",
        form_data.username,
    )

    try:
        user = await service.authenticate(
            email=form_data.username,
            password=form_data.password,
        )

        pair = await service.issue_tokens(
            user=user,
        )

    except ValueError as exc:
        logger.warning(
            "Authentication failed for user=%s: %s",
            form_data.username,
            exc,
        )

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={
                "WWW-Authenticate": "Bearer",
            },
        ) from exc

    except PermissionError as exc:
        logger.warning(
            "Authentication denied for inactive user=%s",
            form_data.username,
        )

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc

    except Exception:
        logger.exception(
            "Unexpected authentication error for user=%s",
            form_data.username,
        )

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Authentication failed",
        ) from None

    logger.info(
        "User authenticated successfully user_id=%s",
        user.id,
    )

    return _login_response(pair)


@router.post(
    "/logout",
    response_model=ApiResponseModel[LogoutResponse],
)
async def logout(
    request: LogoutRequest | None = None,
    current_user: User = Depends(get_current_user),
    service: AuthenticationService = Depends(
        get_authentication_service,
    ),
) -> ApiResponse:
    """
    Log out the current client.

    Revokes the refresh token in the body, if one is given and belongs to
    the caller, so it can't be exchanged again. The access token is
    stateless and stays valid until it expires; the client discards it.
    """

    logger.info(
        "Logout requested",
    )

    if request is not None and request.refresh_token:
        await service.revoke_refresh_token(
            refresh_token=request.refresh_token,
            user_id=str(current_user.id),
        )

    return ApiResponse(
        data=LogoutResponse(
            message="Successfully logged out",
        ),
        message="Logout successful.",
    )


@router.post(
    "/access-token",
    response_model=ApiResponseModel[LoginResponse],
)
async def access_token(
    request: RefreshTokenRequest,
    service: AuthenticationService = Depends(
        get_authentication_service,
    ),
) -> ApiResponse:
    """
    Exchange a refresh token for a new access + refresh token pair.

    The presented refresh token is rotated: it can't be used again, except
    within a short grace window that returns the same new pair. Presenting
    it later revokes every token from that login.
    """

    logger.debug(
        "Access token refresh requested",
    )

    try:
        pair = await service.rotate_refresh_token(
            refresh_token=request.refresh_token,
        )

    except ValueError as exc:
        logger.warning(
            "Access token refresh failed: %s",
            exc,
        )

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={
                "WWW-Authenticate": "Bearer",
            },
        ) from exc

    except Exception:
        logger.exception(
            "Unexpected error while refreshing access token",
        )

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to refresh access token",
        ) from None

    logger.info(
        "Access token refreshed successfully",
    )

    return ApiResponse(
        data=_login_response(pair),
        message="Access token refreshed successfully.",
    )


def _login_response(pair: TokenPair) -> LoginResponse:
    return LoginResponse(
        access_token=pair.access_token,
        token_type="bearer",
        expires_in=pair.expires_in,
        refresh_token=pair.refresh_token,
        refresh_expires_in=pair.refresh_expires_in,
    )
