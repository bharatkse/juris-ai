from __future__ import annotations

import re
from typing import Any

from pydantic import Field, field_validator

from config.base import BaseAppSettings


class SendLimitSettings(BaseAppSettings):
    """
    How many approved messages may go out (repositories/send_slot.py).

    Env only, never a runtime setting: an admin account must not be able to
    raise them. They hold for admins too.
    """

    # Over the last 60 minutes and the last 24 hours, not per clock hour or
    # calendar day. 0 blocks all sends.
    SEND_LIMIT_USER_PER_HOUR: int = Field(default=10, ge=0)
    SEND_LIMIT_USER_PER_DAY: int = Field(default=30, ge=0)
    SEND_LIMIT_GLOBAL_PER_DAY: int = Field(default=100, ge=0)

    @field_validator("*", mode="before")
    @classmethod
    def whole_number(cls, value: Any) -> Any:
        # Without this, "1.0", " 7 " and True would all pass as numbers.
        if isinstance(value, bool) or not re.fullmatch(r"[0-9]+", str(value)):
            raise ValueError("must be a whole number, 0 or more (0 blocks all sends)")
        return value
