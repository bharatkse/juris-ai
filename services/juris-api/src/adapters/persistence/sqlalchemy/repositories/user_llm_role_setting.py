"""
user_llm_role_settings: a user's own pick per LLM role (a global model id;
NULL or no row: the global default). Read at turn start and by the user's
settings API, through the Redis pick cache (application/services/
user_llm_settings.py UserRolePicks); written only by UserLLMSettingsService,
which commits. Never commits.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.dialects import postgresql, sqlite

from adapters.persistence.sqlalchemy.models.user_llm_role_setting import UserLLMRoleSetting
from adapters.persistence.sqlalchemy.repositories.base import BaseRepository
from core.utils.datetime import utcnow


class UserLLMRoleSettingRepository(BaseRepository[UserLLMRoleSetting]):
    _model = UserLLMRoleSetting

    async def picks(self, user_id: str) -> dict[str, str | None]:
        """
        The user's picks: the model id by role name, and its reasoning
        effort under "<role>_effort" (absent or None: the global default /
        Auto).
        """

        result = await self._session.execute(
            select(
                UserLLMRoleSetting.role,
                UserLLMRoleSetting.model_id,
                UserLLMRoleSetting.reasoning_effort,
            ).where(UserLLMRoleSetting.user_id == user_id)
        )
        picks: dict[str, str | None] = {}
        for role, model_id, effort in result.tuples().all():
            picks[str(role)] = model_id
            picks[f"{role}_effort"] = effort
        return picks

    async def put(
        self,
        *,
        user_id: str,
        role: str,
        model_id: str | None,
        reasoning_effort: str | None = None,
    ) -> None:
        """Pick a model (and its effort) for the role (None: follow the global default)."""

        dialect = postgresql if self._session.bind.dialect.name == "postgresql" else sqlite
        statement = dialect.insert(UserLLMRoleSetting).values(
            user_id=user_id,
            role=role,
            model_id=model_id,
            reasoning_effort=reasoning_effort,
            updated_at=utcnow(),
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[UserLLMRoleSetting.user_id, UserLLMRoleSetting.role],
                set_={
                    "model_id": model_id,
                    "reasoning_effort": reasoning_effort,
                    "updated_at": utcnow(),
                },
            )
        )
