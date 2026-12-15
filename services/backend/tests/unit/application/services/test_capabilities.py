"""
CapabilitiesService: what GET /capabilities tells the web client, including
whether users may choose their own models and store their own keys.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from application.services.capabilities import CapabilitiesService
from core.runtime_config import RuntimeConfig


def _service(config: RuntimeConfig, *, can_manage: bool = False) -> CapabilitiesService:
    runtime = MagicMock()
    runtime.current.return_value = config
    rag = MagicMock()
    rag.status.return_value = "enabled"
    authorization = MagicMock()
    authorization.has_permission = AsyncMock(return_value=can_manage)
    return CapabilitiesService(runtime=runtime, rag=rag, authorization=authorization)


@pytest.mark.asyncio
async def test_the_user_settings_flags_follow_the_runtime_settings() -> None:
    capabilities = await _service(
        RuntimeConfig(llm_user_overrides_enabled=True, llm_user_api_keys_enabled=False)
    ).for_user(user_id="user-1")

    assert capabilities.llm_user_overrides is True
    assert capabilities.llm_user_api_keys is False


@pytest.mark.asyncio
async def test_both_flags_are_off_by_default() -> None:
    capabilities = await _service(RuntimeConfig(), can_manage=True).for_user(user_id="admin-1")

    assert (capabilities.llm_user_overrides, capabilities.llm_user_api_keys) == (False, False)
    assert capabilities.can_manage_settings is True
