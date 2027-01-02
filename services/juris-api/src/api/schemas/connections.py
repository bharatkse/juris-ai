"""The user's own connections to integrations, such as Gmail."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Connection(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    active: bool = Field(description="False: it has ended, and the user has to connect again.")
    address: str | None = Field(
        default=None,
        description="The connected account's address. Absent once the connection ended.",
    )
    connected_at: datetime


class IntegrationResponse(BaseModel):
    """A service we support, and the user's connection to it."""

    model_config = ConfigDict(from_attributes=True)

    integration: str = Field(description="Its name in addresses, such as `gmail`.")
    available: bool = Field(description="Whether it is set up here.")
    connection: Connection | None = Field(
        default=None, description="Absent: the user hasn't connected it."
    )


class IntegrationsResponse(BaseModel):
    integrations: list[IntegrationResponse] = Field(
        description="Every integration, also those not set up. Empty while the MCP gateway is off."
    )


class ConnectionSignInResponse(BaseModel):
    url: str = Field(description="The vendor's page. Send the browser there.")
    flow: str = Field(
        description=(
            "A secret that proves who comes back from the vendor. Keep it in an HttpOnly "
            "cookie for the callback address only."
        )
    )


class ConnectionSignInRequest(BaseModel):
    """What the vendor sent to the callback address, with the cookie's `flow`."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    flow: str = Field(min_length=1, max_length=4096)
    state: str = Field(min_length=1, max_length=4096)
    code: str = Field(min_length=1, max_length=4096)


class ConnectionSignInResult(StrEnum):
    CONNECTED = "connected"
    # Something was left unticked on the vendor's page.
    PERMISSION_MISSING = "permission_missing"
    # Too late, used before, or from another browser.
    EXPIRED = "expired"
    REFUSED = "refused"
    UNAVAILABLE = "unavailable"


class ConnectionSignInResultResponse(BaseModel):
    result: ConnectionSignInResult


class DisconnectedResponse(BaseModel):
    revoked: bool = Field(
        description=(
            "Whether the vendor was told as well. If not, the user can remove the access on "
            "the vendor's own page. The connection is deleted here either way."
        )
    )
