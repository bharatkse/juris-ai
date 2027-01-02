"""The user's own Gmail connection."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class GmailConnection(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    active: bool = Field(description="False: it has ended, and the user has to connect again.")
    address: str | None = Field(
        default=None, description="Emails go out from it. Absent once the connection ended."
    )
    connected_at: datetime


class GmailStatusResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    available: bool = Field(description="Whether sending from Gmail is set up here.")
    connection: GmailConnection | None = Field(
        default=None, description="Absent: the user hasn't connected Gmail."
    )


class GmailSignInResponse(BaseModel):
    url: str = Field(description="Google's page. Send the browser there.")
    flow: str = Field(
        description=(
            "A secret that proves who comes back from Google. Keep it in an HttpOnly cookie "
            "for the callback address only."
        )
    )


class GmailSignInRequest(BaseModel):
    """What Google posted to the callback address, with the cookie's `flow`."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    flow: str = Field(min_length=1, max_length=4096)
    state: str = Field(min_length=1, max_length=4096)
    code: str = Field(min_length=1, max_length=4096)


class GmailSignInResult(StrEnum):
    CONNECTED = "connected"
    # Sending was left unticked on Google's page.
    SENDING_NOT_ALLOWED = "sending_not_allowed"
    # Too late, used before, or from another browser.
    EXPIRED = "expired"
    REFUSED = "refused"
    UNAVAILABLE = "unavailable"


class GmailSignInResultResponse(BaseModel):
    result: GmailSignInResult


class GmailDisconnectedResponse(BaseModel):
    revoked: bool = Field(
        description=(
            "Whether Google was told as well. If not, the user can remove the access on "
            "Google's own page. The connection is deleted here either way."
        )
    )
