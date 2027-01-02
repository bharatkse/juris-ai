from __future__ import annotations

import re
from typing import Any

from pydantic import Field, field_validator

from config.base import BaseAppSettings


class ConversationSettings(BaseAppSettings):
    """What happens to conversations their user deleted."""

    # Days after a conversation is deleted until it is deleted for good, with
    # its messages, approvals and actions (application/services/
    # conversation_purge.py). Empty: never. Env only, never a runtime setting:
    # it can't be undone. Nothing is purged on a database until that was
    # confirmed there, and again once the period gets shorter.
    CONVERSATION_PURGE_DAYS: int | None = Field(default=30, ge=1, le=36_500)

    @field_validator("CONVERSATION_PURGE_DAYS", mode="before")
    @classmethod
    def whole_days_or_empty(cls, value: Any) -> Any:
        # Without this, "1.0", " 7 " and True would all pass as numbers.
        if value is None or value == "":
            return None
        if isinstance(value, bool) or not re.fullmatch(r"[0-9]+", str(value)):
            raise ValueError("must be a whole number of days, 1 or more, or empty for never")
        return value
