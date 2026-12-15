"""
CapabilitiesService: what GET /capabilities tells the web client, including
whether users may choose their own models and store their own keys, and
whether the user may manage settings.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from application.services.capabilities import CapabilitiesService
from core.runtime_config import RuntimeConfig


def _service(
    config: RuntimeConfig, *, can_manage: bool = False, key_storage: bool = True
) -> CapabilitiesService:
    runtime = MagicMock()
    runtime.current.return_value = config
    rag = MagicMock()
    rag.status.return_value = "enabled"
    access = MagicMock()
    access.can_manage = AsyncMock(return_value=can_manage)
    return CapabilitiesService(
        runtime=runtime, rag=rag, settings_access=access, key_storage_configured=key_storage
    )


@pytest.mark.asyncio
async def test_the_user_settings_flags_follow_the_runtime_settings() -> None:
    capabilities = await _service(
        RuntimeConfig(llm_user_overrides_enabled=True, llm_user_api_keys_enabled=False)
    ).for_user(user_id="user-1")

    assert capabilities.llm_user_overrides is True
    assert capabilities.llm_user_api_keys is False


@pytest.mark.asyncio
async def test_both_flags_are_on_by_default() -> None:
    capabilities = await _service(RuntimeConfig()).for_user(user_id="user-1")

    assert (capabilities.llm_user_overrides, capabilities.llm_user_api_keys) == (True, True)


@pytest.mark.asyncio
@pytest.mark.parametrize("can_manage", [True, False])
async def test_can_manage_settings_comes_from_the_settings_access_policy(
    can_manage: bool,
) -> None:
    capabilities = await _service(RuntimeConfig(), can_manage=can_manage).for_user(user_id="user-1")

    assert capabilities.can_manage_settings is can_manage


@pytest.mark.asyncio
@pytest.mark.parametrize("configured", [True, False])
async def test_key_storage_configured_is_reported(configured: bool) -> None:
    capabilities = await _service(RuntimeConfig(), key_storage=configured).for_user(
        user_id="user-1"
    )

    assert capabilities.llm_key_storage_configured is configured
