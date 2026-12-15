"""
LLM resolver composition.

- build_llm_resolver(): the LLMResolver with the static Groq (judges,
  summarization, planner failover) and local clients, and a factory that
  builds a hosted client per (provider, model) the first time an LLM role
  names it (xAI is only ever built that way).
- RoleLLMResolver / RoleBoundLLMClient: the LLM roles (core/llm_roles.py).
  The planner and the agents are given a RoleBoundLLMClient, which on
  every call reads the turn's pinned runtime config
  (core.runtime_config.current_runtime_config(), set per turn by
  AIOrchestrator), so a role changed mid-turn applies from the next turn,
  and never needs a restart. Clients stay process-lifetime singletons;
  only the role -> client mapping is resolved per call.
- build_credential_store(): the CredentialStore the hosted clients read
  their API key through on every call; build_storage_cipher(): the master
  keys it (and the rotation script) seal and open stored keys with.
- build_transport_keyring(): the RSA key the admin UI encrypts a provider
  key to (CREDENTIAL_TRANSPORT_PRIVATE_KEY); ResolverProviderProber: the
  admin key test, through the pooled clients.

Split out from factories/clients.py so provider wiring can grow without
bloating the client composition entrypoint.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING

from adapters.clients.llm.base import LLM_ROLE_METADATA_KEY, LLMClient
from adapters.clients.llm.groq import GroqClient
from adapters.clients.llm.local import LocalLLMClient, LocalLLMOptions
from adapters.clients.llm.xai import XAIClient
from adapters.clients.resolver import LLMResolver
from adapters.credentials.encrypted_store import EncryptedCredentialStore
from adapters.persistence.sqlalchemy.session import session_factory
from adapters.security.credential_crypto import StorageCipher, TransportKeyring
from config.model_catalog import ModelCapabilities
from core.credentials import CredentialStore
from core.dto.clients.llm import LLMRequestDTO, LLMResponseDTO, LLMStreamChunkDTO
from core.enums import LLMProviderEnum
from core.exceptions.client import ClientConfigurationError
from core.exceptions.credentials import CredentialStorageConfigError
from core.llm_roles import LLMRoleConfig, LLMRoleEnum
from core.runtime_config import RuntimeConfig, current_runtime_config

if TYPE_CHECKING:
    from config.settings import Settings


def build_storage_cipher(*, settings: Settings) -> StorageCipher | None:
    """
    The master keys stored provider keys are sealed under: the current
    LLM_CREDENTIALS_MASTER_KEY and, during a rotation, the previous one.
    None when no master key is set. Shared by the credential store and the
    rotation script (scripts/python/rotate_llm_credentials.py).
    """

    master_keys = settings.security.llm_credential_master_keys
    if not master_keys:
        return None
    return StorageCipher(
        keys=master_keys, current_version=settings.security.LLM_CREDENTIALS_KEY_VERSION
    )


def build_credential_store(*, settings: Settings) -> EncryptedCredentialStore:
    """
    Provider API keys: stored ones (llm_provider_settings, sealed under
    LLM_CREDENTIALS_MASTER_KEY) over the env vars. Without a master key the
    store serves env keys only, and main.py's startup check refuses to run
    if the table holds rows. Reads as the restricted app role.
    """

    return EncryptedCredentialStore(
        session_factory=session_factory,
        cipher=build_storage_cipher(settings=settings),
        env_keys={
            LLMProviderEnum.GROQ: settings.llm.GROQ_API_KEY,
            LLMProviderEnum.XAI: settings.llm.XAI_API_KEY,
        },
        ttl_seconds=settings.features.RUNTIME_SETTINGS_TTL_S,
    )


def build_transport_keyring(*, settings: Settings) -> TransportKeyring | None:
    """
    None when CREDENTIAL_TRANSPORT_PRIVATE_KEY isn't set (keys can't be set
    from the admin UI). A key that isn't an RSA PEM of 3072 bits or more
    stops startup (CredentialStorageConfigError).
    """

    keys = settings.security.credential_transport_keys
    if not keys:
        return None
    try:
        return TransportKeyring(keys=keys, current_kid=settings.security.CREDENTIAL_TRANSPORT_KID)
    except ValueError as exc:
        raise CredentialStorageConfigError(str(exc)) from None


class ResolverProviderProber:
    """
    The admin key test (LLMCredentialService.test): the provider's pooled
    client lists its models with the current key. Uses the static Groq
    client and the xAI client for XAI_MODEL, so a test builds nothing new
    after the first.
    """

    def __init__(self, *, resolver: LLMResolver, settings: Settings) -> None:
        self._resolver = resolver
        self._models = {
            LLMProviderEnum.GROQ: settings.llm.GROQ_MODEL,
            LLMProviderEnum.XAI: settings.llm.XAI_MODEL,
        }

    async def probe(self, provider: LLMProviderEnum) -> None:
        model = self._models.get(provider)
        if model is None:
            raise ClientConfigurationError(message=f"No key test for '{provider.value}'.")
        client = self._resolver.client_for(provider, model)
        if not isinstance(client, GroqClient | XAIClient):
            raise ClientConfigurationError(message=f"No key test for '{provider.value}'.")
        await client.probe()


def hosted_providers_in_use(settings: Settings, config: RuntimeConfig) -> set[LLMProviderEnum]:
    """
    The providers that need an API key in this configuration: Groq (judges,
    summarization), the planner's failover provider if set, and each LLM
    role's provider unless local. Checked at startup
    (EncryptedCredentialStore.verify_startup) for a warning.
    """

    providers = {LLMProviderEnum.GROQ}
    names = [config.llm_routing.provider, config.llm_query.provider]
    if settings.llm.PLANNER_FAILOVER_PROVIDER:
        names.append(settings.llm.PLANNER_FAILOVER_PROVIDER)
    providers.update(LLMProviderEnum(name) for name in names)
    providers.discard(LLMProviderEnum.LOCAL)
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

    def hosted_client(provider: LLMProviderEnum, model: str) -> LLMClient:
        """A role's (provider, model) the static clients don't serve."""

        if provider is LLMProviderEnum.GROQ:
            return GroqClient(
                credentials=store,
                model=model,
                send_response_schema=settings.llm.GROQ_SEND_RESPONSE_SCHEMA,
            )
        if provider is LLMProviderEnum.XAI:
            return XAIClient(
                credentials=store,
                model=model,
                base_url=settings.llm.XAI_BASE_URL,
                timeout_s=settings.llm.XAI_TIMEOUT_S,
            )
        raise ClientConfigurationError(message=f"No hosted LLM client for '{provider.value}'.")

    return LLMResolver(
        clients={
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
        },
        default_provider=LLMProviderEnum.GROQ,
        client_factory=hosted_client,
    )


class RoleLLMResolver:
    """
    An LLM role's client for the current call: reads the role from the
    turn's pinned runtime config every time, never once at construction.
    """

    def __init__(
        self,
        *,
        resolver: LLMResolver,
        catalog: Mapping[str, Mapping[str, ModelCapabilities]],
        config: Callable[[], RuntimeConfig] = current_runtime_config,
    ) -> None:
        self._resolver = resolver
        self._catalog = catalog
        self._config = config

    def takes_reasoning_effort(self, role_config: LLMRoleConfig) -> bool:
        """Whether the role's model accepts reasoning_effort (LLM_MODEL_CATALOG)."""

        entry = self._catalog.get(role_config.provider, {}).get(role_config.model)
        return entry is not None and entry.supports_reasoning_effort

    def role_config(self, role: LLMRoleEnum) -> LLMRoleConfig:
        config = self._config()
        return config.llm_routing if role is LLMRoleEnum.ROUTING else config.llm_query

    def get(self, role: LLMRoleEnum) -> LLMClient:
        return self.client_for(self.role_config(role))

    def client_for(self, role_config: LLMRoleConfig) -> LLMClient:
        return self._resolver.client_for(LLMProviderEnum(role_config.provider), role_config.model)


class RoleBoundLLMClient(LLMClient):
    """
    The LLMClient the planner (routing) and the agents (query) are given.

    Each call resolves the role (RoleLLMResolver) and delegates to that
    client's own generate()/stream(), which do the metrics, token usage and
    span, so nothing is counted twice. The request is bound to the role:
    its model, its temperature when set, its max_tokens as a cap (the
    smaller of the caller's and the role's), its reasoning_effort when the
    model takes it (otherwise none is sent), and the role name in metadata
    for the span and the token usage record. ``provider`` and ``model`` report the current
    role, so token budgets (limits_for(model)) and the planner's circuit
    breaker follow a change.
    """

    def __init__(self, *, resolver: RoleLLMResolver, role: LLMRoleEnum) -> None:
        self._roles = resolver
        self._role = role

    def __repr__(self) -> str:
        return f"RoleBoundLLMClient(role={self._role.value})"

    @property
    def role(self) -> LLMRoleEnum:
        return self._role

    @property
    def provider(self) -> str:
        return self._roles.role_config(self._role).provider

    @property
    def model(self) -> str:
        return self._roles.role_config(self._role).model

    @property
    def sends_response_schema(self) -> bool:
        return self._roles.get(self._role).sends_response_schema

    async def generate(self, *, request: LLMRequestDTO) -> LLMResponseDTO:
        role_config = self._roles.role_config(self._role)
        client = self._roles.client_for(role_config)
        return await client.generate(request=self._bind(request, role_config))

    async def _generate(self, *, request: LLMRequestDTO) -> LLMResponseDTO:
        # Unused: generate() is overridden. Kept for the abstract contract.
        return await self.generate(request=request)

    async def stream(self, *, request: LLMRequestDTO) -> AsyncIterator[LLMStreamChunkDTO]:
        role_config = self._roles.role_config(self._role)
        client = self._roles.client_for(role_config)
        async for chunk in client.stream(request=self._bind(request, role_config)):
            yield chunk

    def _bind(self, request: LLMRequestDTO, role_config: LLMRoleConfig) -> LLMRequestDTO:
        inference = request.inference
        max_tokens = inference.max_output_tokens
        if role_config.max_tokens is not None:
            max_tokens = (
                role_config.max_tokens
                if max_tokens is None
                else min(max_tokens, role_config.max_tokens)
            )
        return replace(
            request,
            inference=replace(
                inference,
                model=role_config.model,
                temperature=(
                    role_config.temperature
                    if role_config.temperature is not None
                    else inference.temperature
                ),
                max_output_tokens=max_tokens,
                reasoning_effort=(
                    role_config.reasoning_effort
                    if self._roles.takes_reasoning_effort(role_config)
                    else None
                ),
            ),
            metadata={**request.metadata, LLM_ROLE_METADATA_KEY: self._role.value},
        )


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
