"""
A provider whose key is server-side only (ProviderSpec.key_entry False:
Anthropic, ANTHROPIC_API_KEY) refuses a key sent from Settings -> Models
before the envelope is opened or anything is written.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from application.services.llm_credentials import LLMCredentialService
from config.llm_providers import default_llm_providers
from core.exceptions.credentials import LLMKeyEntryDisabledError


async def test_storing_an_anthropic_key_from_the_ui_is_refused() -> None:
    store, transport, lister = MagicMock(), MagicMock(), MagicMock()
    service = LLMCredentialService(
        MagicMock(),
        store=store,
        transport=transport,
        key_checker=lister,
        providers=default_llm_providers(),
    )

    with pytest.raises(LLMKeyEntryDisabledError) as raised:
        await service.set(
            provider="anthropic", envelope=MagicMock(), actor_user_id="u", request_id=None
        )

    assert raised.value.status_code == 422
    assert raised.value.error_code == "LLM_KEY_ENTRY_DISABLED"
    assert transport.mock_calls == [] and store.mock_calls == []
