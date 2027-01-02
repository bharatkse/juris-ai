"""
Registry entries. What a tool may do (read or write) is decided here, by us,
never from the annotations a vendor's server sends.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

# Also the path segment of the server's endpoint and metadata URLs.
SERVER_NAME_PATTERN = r"^[a-z0-9][a-z0-9-]{0,62}$"


class ToolAccess(StrEnum):
    READ = "read"
    WRITE = "write"


class ToolEntry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1)
    # A tool nobody classified counts as a write.
    access: ToolAccess = ToolAccess.WRITE
    # Arguments that name who receives something. A call can be found in the
    # audit by them; every other argument is only stored encrypted.
    recipients: tuple[str, ...] = ()
    # tool_schema_hash() of the definition that was reviewed.
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ServerEntry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(pattern=SERVER_NAME_PATTERN)
    url: str
    # Required, so nobody registers a sandbox without saying so.
    sandbox: bool
    # Run by us (True) or by a third party.
    internal: bool
    # Its calls need the user's own connection to this integration, and go
    # through its code (vendors/). Such a server is asked only when a call
    # needs it.
    integration: str | None = Field(default=None, pattern=SERVER_NAME_PATTERN)
    tools: tuple[ToolEntry, ...] = Field(min_length=1)
