"""
SettingsAccessPolicy: the one manage_settings check. With
SETTINGS_OPEN_TO_ALL_USERS on, every signed-in user passes without a role
lookup; off, the user's DB role decides.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from application.authorization.settings_access import SettingsAccessPolicy
from core.enums import ActionTypeEnum


def _authorization(*, grants: bool) -> MagicMock:
    authorization = MagicMock()
    authorization.has_permission = AsyncMock(return_value=grants)
    return authorization


@pytest.mark.asyncio
async def test_open_to_all_users_passes_without_the_permission() -> None:
    authorization = _authorization(grants=False)
    policy = SettingsAccessPolicy(authorization=authorization, open_to_all_users=True)

    assert await policy.can_manage(user_id="user-1") is True
    authorization.has_permission.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("grants", [True, False])
async def test_closed_the_role_decides(grants: bool) -> None:
    authorization = _authorization(grants=grants)
    policy = SettingsAccessPolicy(authorization=authorization, open_to_all_users=False)

    assert await policy.can_manage(user_id="user-1") is grants
    authorization.has_permission.assert_awaited_once_with(
        user_id="user-1", permission=ActionTypeEnum.MANAGE_SETTINGS
    )
