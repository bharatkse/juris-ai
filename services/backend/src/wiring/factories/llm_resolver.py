"""
LLM resolver composition.

Builds the LLMResolver with all configured providers (Groq, xAI when
XAI_MODEL is set, local), and the CredentialStore the hosted ones read
their API key through on every call. Split out from factories/clients.py
so provider wiring can grow (new providers, retries, health checks)
without bloating the client composition entrypoint.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from adapters.clients.llm.base import LLMClient
from adapters.clients.llm.groq import GroqClient
from adapters.clients.llm.local import LocalLLMClient, LocalLLMOptions
from adapters.clients.llm.xai import XAIClient
from adapters.clients.resolver import LLMResolver
from adapters.credentials.encrypted_store import EncryptedCredentialStore
from adapters.persistence.sqlalchemy.session import session_factory
from adapters.security.credential_crypto import StorageCipher
from core.credentials import CredentialStore
from core.enums import LLMProviderEnum
from core.runtime_config import RuntimeConfig, current_runtime_config

if TYPE_CHECKING:
    from config.settings import Settings


def build_credential_store(*, settings: Settings) -> EncryptedCredentialStore:
    """
    Provider API keys: stored ones (llm_provider_credentials, sealed under
    LLM_CREDENTIALS_MASTER_KEY) over the env vars. Without a master key the
    store serves env keys only, and main.py's startup check refuses to run
    if the table holds rows. Reads as the restricted app role.
    """

    master_keys = settings.security.llm_credential_master_keys
    cipher = (
        StorageCipher(
            keys=master_keys, current_version=settings.security.LLM_CREDENTIALS_KEY_VERSION
        )
        if master_keys
        else None
    )
    return EncryptedCredentialStore(
        session_factory=session_factory,
        cipher=cipher,
        env_keys={
            LLMProviderEnum.GROQ: settings.llm.GROQ_API_KEY,
            LLMProviderEnum.XAI: settings.llm.XAI_API_KEY,
        },
        ttl_seconds=settings.features.RUNTIME_SETTINGS_TTL_S,
    )


def hosted_providers_in_use(settings: Settings) -> set[LLMProviderEnum]:
    """
    The providers that need an API key in this configuration: Groq (agents
    and judges) and the planner's failover provider, if set. Checked at
    startup (EncryptedCredentialStore.verify_startup) for a warning.
    """

    providers = {LLMProviderEnum.GROQ}
    if settings.llm.PLANNER_FAILOVER_PROVIDER:
        failover = LLMProviderEnum(settings.llm.PLANNER_FAILOVER_PROVIDER)
        if failover is not LLMProviderEnum.LOCAL:
            providers.add(failover)
    return providers


def build_llm_resolver(
    *,
    settings: Settings,
    credentials: CredentialStore | None = None,
) -> LLMResolver:
    """
    ``credentials``: the application's shared store (ClientContainer).
    Omitted (scripts, the one-off API dependency), one is built here.
    """

    store = credentials if credentials is not None else build_credential_store(settings=settings)
    clients: dict[LLMProviderEnum, LLMClient] = {
        LLMProviderEnum.GROQ: GroqClient(
            credentials=store,
            model=settings.llm.GROQ_MODEL,
            send_response_schema=settings.llm.GROQ_SEND_RESPONSE_SCHEMA,
        ),
        LLMProviderEnum.LOCAL: LocalLLMClient(
            base_url=settings.llm.LLM_LOCAL_BASE_URL,
            model=settings.llm.LLM_LOCAL_MODEL,
            keep_alive=settings.llm.LLM_LOCAL_KEEP_ALIVE,
            connect_timeout_seconds=settings.llm.LLM_LOCAL_CONNECT_TIMEOUT_S,
            # llm.local.* runtime settings, read on every call (and by
            # the warm-up), so a change applies without a restart.
            options=lambda: local_llm_options(
                current_runtime_config(),
                connect_timeout_s=settings.llm.LLM_LOCAL_CONNECT_TIMEOUT_S,
            ),
        ),
    }
    if settings.llm.XAI_MODEL:
        clients[LLMProviderEnum.XAI] = XAIClient(
            credentials=store,
            model=settings.llm.XAI_MODEL,
            base_url=settings.llm.XAI_BASE_URL,
            timeout_s=settings.llm.XAI_TIMEOUT_S,
        )
    return LLMResolver(clients=clients, default_provider=LLMProviderEnum.GROQ)


def local_llm_options(config: RuntimeConfig, *, connect_timeout_s: float | None) -> LocalLLMOptions:
    """The Ollama call options for one request's runtime config."""

    return LocalLLMOptions(
        base_url=config.local_base_url,
        model=config.local_model,
        timeout_s=config.local_timeout_s,
        connect_timeout_s=connect_timeout_s,
        num_ctx=config.local_num_ctx,
        keep_alive=config.local_keep_alive,
        think=config.local_think,
    )
