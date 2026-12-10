from pydantic import BaseModel, Field


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    refresh_token: str = Field(
        description="Refresh JWT. Single use: each refresh returns a new one.",
    )
    refresh_expires_in: int = Field(
        description="Seconds until the refresh token expires.",
    )


class LogoutResponse(BaseModel):
    message: str


class RefreshTokenRequest(BaseModel):
    refresh_token: str


class LogoutRequest(BaseModel):
    refresh_token: str | None = Field(
        default=None,
        description="The refresh token to revoke. Optional: logout succeeds without it.",
    )
