"""
user_llm_role_settings: users' own LLM role choices. Read once per turn (at
turn start, wiring/llm_turn_config.py) and by the user's settings API;
written only by UserLLMSettingsService, which commits. Never commits.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from adapters.persistence.sqlalchemy.models.user_llm_role_setting import UserLLMRoleSetting
from adapters.persistence.sqlalchemy.repositories.base import BaseRepository


class UserLLMRoleSettingRepository(BaseRepository[UserLLMRoleSetting]):
    _model = UserLLMRoleSetting

    async def for_user(self, user_id: str) -> dict[str, UserLLMRoleSetting]:
        """The user's choices by role name."""

        result = await self._session.execute(
            select(UserLLMRoleSetting).where(UserLLMRoleSetting.user_id == user_id)
        )
        return {row.role: row for row in result.scalars().all()}

    async def write(
        self, *, user_id: str, role: str, values: dict[str, Any], expected_version: int
    ) -> int | None:
        """
        Store the choice if still at ``expected_version`` (0: none yet).
        Returns the new version, or None when the version is stale.
        """

        if expected_version == 0:
            try:
                async with self._session.begin_nested():
                    await self._session.execute(
                        insert(UserLLMRoleSetting).values(
                            user_id=user_id, role=role, version=1, **values
                        )
                    )
            except IntegrityError:
                return None
            return 1
        result = await self._session.execute(
            update(UserLLMRoleSetting)
            .where(
                UserLLMRoleSetting.user_id == user_id,
                UserLLMRoleSetting.role == role,
                UserLLMRoleSetting.version == expected_version,
            )
            .values(version=UserLLMRoleSetting.version + 1, **values)
            .returning(UserLLMRoleSetting.version)
        )
        return result.scalar_one_or_none()

    async def remove(self, *, user_id: str, role: str, expected_version: int) -> bool:
        """Delete the choice if still at ``expected_version``; False when stale or absent."""

        result = await self._session.execute(
            delete(UserLLMRoleSetting)
            .where(
                UserLLMRoleSetting.user_id == user_id,
                UserLLMRoleSetting.role == role,
                UserLLMRoleSetting.version == expected_version,
            )
            .returning(UserLLMRoleSetting.role)
        )
        return result.scalar_one_or_none() is not None
