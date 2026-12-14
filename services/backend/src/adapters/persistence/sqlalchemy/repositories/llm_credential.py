"""
Provider credential persistence (llm_provider_credentials).

Read by EncryptedCredentialStore (adapters/credentials/encrypted_store.py),
which keeps the sealed rows, never the plaintext, in memory. Never commits.
"""

from __future__ import annotations

from sqlalchemy import select

from adapters.persistence.sqlalchemy.models.llm_credential import LLMProviderCredential
from adapters.persistence.sqlalchemy.repositories.base import BaseRepository

# Postgres channel a credential write notifies (payload: the provider), so
# every API worker drops its cached rows (wiring/runtime_settings.py listens).
LLM_CREDENTIALS_CHANNEL = "llm_credentials_changed"


class LLMCredentialRepository(BaseRepository[LLMProviderCredential]):
    _model = LLMProviderCredential

    async def list_all(self) -> list[LLMProviderCredential]:
        result = await self._session.execute(select(LLMProviderCredential))
        return list(result.scalars().all())
