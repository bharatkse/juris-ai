"""
CapabilitiesService: what GET /capabilities tells the web client, including
whether users may choose their own models, and whether the user may manage
settings (provider keys among them).
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from application.services.capabilities import CapabilitiesService
from core.runtime_config import RuntimeConfig


def _service(
    config: RuntimeConfig, *, can_manage: bool = False, purge_days: int | None = None
) -> CapabilitiesService:
    runtime = MagicMock()
    runtime.current.return_value = config
    rag = MagicMock()
    rag.status.return_value = "enabled"
    authorization = MagicMock()
    authorization.has_permission = AsyncMock(return_value=can_manage)
    purge = MagicMock(promised_days=AsyncMock(return_value=purge_days))
    return CapabilitiesService(runtime=runtime, rag=rag, authorization=authorization, purge=purge)


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [True, False])
async def test_the_user_models_flag_follows_the_runtime_settings(enabled: bool) -> None:
    capabilities = await _service(RuntimeConfig(llm_user_overrides_enabled=enabled)).for_user(
        user_id="user-1"
    )

    assert capabilities.llm_user_overrides is enabled


@pytest.mark.asyncio
async def test_user_models_are_on_by_default() -> None:
    capabilities = await _service(RuntimeConfig()).for_user(user_id="user-1")

    assert capabilities.llm_user_overrides is True


@pytest.mark.asyncio
@pytest.mark.parametrize("can_manage", [True, False])
async def test_can_manage_settings_comes_from_the_access_policy(
    can_manage: bool,
) -> None:
    capabilities = await _service(RuntimeConfig(), can_manage=can_manage).for_user(user_id="user-1")

    assert capabilities.can_manage_settings is can_manage


@pytest.mark.asyncio
@pytest.mark.parametrize("days", [30, None])
async def test_the_purge_period_is_what_can_be_promised(days: int | None) -> None:
    capabilities = await _service(RuntimeConfig(), purge_days=days).for_user(user_id="user-1")

    assert capabilities.conversation_purge_days == days
