"""
Who may manage settings (the manage_settings permission): the one check
behind every settings, provider key and usage admin route
(api/dependencies/system_settings.py require_settings_admin) and
/capabilities can_manage_settings.

TEMPORARY: with SETTINGS_OPEN_TO_ALL_USERS on (the default until role-based
settings UI exists) every signed-in user may; otherwise the user's DB role
must grant manage_settings. Other permissions never go through here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.enums import ActionTypeEnum

if TYPE_CHECKING:
    from application.authorization.service import AuthorizationService


class SettingsAccessPolicy:
    def __init__(self, *, authorization: AuthorizationService, open_to_all_users: bool) -> None:
        self._authorization = authorization
        self._open_to_all_users = open_to_all_users

    async def can_manage(self, *, user_id: str) -> bool:
        if self._open_to_all_users:
            return True
        return await self._authorization.has_permission(
            user_id=user_id, permission=ActionTypeEnum.MANAGE_SETTINGS
        )
