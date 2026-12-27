"""
LLM resolver composition.

- build_llm_resolver(): the LLMResolver with the static internal-provider
  and local clients, the internal client (judges, summarization, memory
  extraction: the hosted one with a usable key, else local), and a factory
  that builds a client per (provider, model) the first time an LLM role
  names it. Every client comes from the provider spec
  (config/llm_providers.yaml) through the adapter registry
  (adapters/clients/llm/registry.py): no provider is named here.
- RoleLLMResolver / RoleBoundLLMClient: the LLM roles (core/llm_roles.py).
  The planner and the agents are given a RoleBoundLLMClient, which on
  every call reads the turn's pinned runtime config
  (core.runtime_config.current_runtime_config(), set per turn by
  AIOrchestrator), so a role changed mid-turn applies from the next turn,
  and never needs a restart. Clients stay process-lifetime singletons;
  only the role -> client mapping is resolved per call.
- build_credential_store(): the CredentialStore the hosted clients read
  their API key through on every call, sealing and opening stored keys
  with a key derived from JWT_SECRET_KEY (build_storage_cipher()).
- build_transport_key(): the P-256 key the browser encrypts a provider key
  to, also derived from JWT_SECRET_KEY; ResolverModelChecker: a user
  model's check, through the pooled clients.

Split out from factories/clients.py so provider wiring can grow without
bloating the client composition entrypoint.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict

from adapters.clients.llm.base import LLM_ROLE_METADATA_KEY, LLMClient
from adapters.clients.llm.http_timeouts import LLMHTTPTimeouts
from adapters.clients.llm.internal import InternalLLMClient
from adapters.clients.llm.registry import AdapterContext, build_client, check_adapters
from adapters.clients.resolver import LLMResolver
from adapters.credentials.encrypted_store import EncryptedCredentialStore
from adapters.persistence.sqlalchemy.session import session_factory
from adapters.security.credential_crypto import StorageCipher, TransportKey
from config.llm_providers import StructuredOutputMode, check_validate_url, llm_spec
from config.model_catalog import ModelCapabilities, sendable_reasoning_effort
from core.credentials import CredentialStore
from core.dto.clients.llm import (
    LLMMessageDTO,
    LLMRequestDTO,
    LLMResponseDTO,
    LLMStreamChunkDTO,
)
from core.dto.inference import LLMInferenceConfig, ReasoningEffort
from core.enums import MessageRoleEnum
from core.exceptions.client import ClientConfigurationError
from core.llm_models import LOCAL_PROVIDER, ListedModel, ModelNotListedError
from core.llm_roles import LLMRoleConfig, LLMRoleEnum
from core.runtime_config import RuntimeConfig, current_runtime_config

if TYPE_CHECKING:
    from config.settings import Settings


def build_storage_cipher(*, settings: Settings) -> StorageCipher:
    """Stored provider keys' AES-256-GCM key, derived from JWT_SECRET_KEY (HKDF)."""

    return StorageCipher(app_secret=settings.security.JWT_SECRET_KEY)


def build_credential_store(*, settings: Settings) -> EncryptedCredentialStore:
    """
    Provider API keys: the stored shared one over the env var. Reads as the
    restricted app role.
    """

    return EncryptedCredentialStore(
        session_factory=session_factory,
        cipher=build_storage_cipher(settings=settings),
        env_keys={
            name: settings.llm.api_key_for(name)
            for name, info in settings.llm.LLM_PROVIDERS.items()
            if info.needs_key
        },
        ttl_seconds=settings.features.RUNTIME_SETTINGS_TTL_S,
    )


def build_transport_key(*, settings: Settings) -> TransportKey:
    """The browser's ECIES target, derived from JWT_SECRET_KEY: the same on every worker."""

    return TransportKey(app_secret=settings.security.JWT_SECRET_KEY)


class _CheckDecision(BaseModel):
    """The trivial schema a model check asks for: can the model fill it?"""

    model_config = ConfigDict(extra="forbid")

    ok: bool


# Room for a reasoning model's thinking: reasoning tokens count toward
# max_tokens, and at 64 the JSON was cut off (400
# json_validate_failed, so a working model was marked failed). A real
# answer to this prompt takes ~100 completion tokens.
_CHECK_MAX_OUTPUT_TOKENS = 1024

_CHECK_REQUEST = LLMRequestDTO(
    messages=(
        LLMMessageDTO(
            role=MessageRoleEnum.USER,
            content='Reply with the JSON object {"ok": true} and nothing else.',
        ),
    ),
    inference=LLMInferenceConfig(
        temperature=0.0, max_output_tokens=_CHECK_MAX_OUTPUT_TOKENS, structured_output=True
    ),
)


class ResolverModelChecker:
    """
    Lists a provider's models and checks one (application/services/
    llm_model_sync.py): each client's own list_models(); a check is the model listed, then a tiny structured call
    (the planner and the agents only call generate_structured()). The call
    goes through the pooled client, so it is recorded in usage like any
    call. Raises the clients' sanitized errors; ModelNotListedError when
    the provider doesn't list the model. The caller bounds the time.
    """

    def __init__(self, *, resolver: LLMResolver, settings: Settings) -> None:
        self._resolver = resolver
        self._llm = settings.llm

    async def list_models(self, provider: str) -> list[ListedModel]:
        """
        The provider's models with its current key (the key test, and a
        sync): only the catalog's for a catalog_only provider, and never a
        model the catalog disables.
        """

        # Any model of the provider would do: listing uses no model.
        client = self._resolver.client_for(provider, self._llm.default_model_for(provider))
        catalog = self._llm.LLM_MODEL_CATALOG.get(provider, {})
        catalog_only = self._llm.LLM_PROVIDERS[provider].catalog_only

        def offered(model: str) -> bool:
            entry = catalog.get(model)
            return not catalog_only if entry is None else entry.enabled

        return [item for item in await client.list_models() if offered(item.model)]

    async def validate_key(self, provider: str) -> None:
        """The key check: the spec's validate_url, or the model list."""

        client = self._resolver.client_for(provider, self._llm.default_model_for(provider))
        await client.validate_key()

    async def check(self, provider: str, model: str) -> None:
        names = {item.model for item in await self.list_models(provider)}
        if model not in names and f"{model}:latest" not in names:
            raise ModelNotListedError()
        client = self._resolver.client_for(provider, model)
        await client.generate_structured(
            request=replace(
                _CHECK_REQUEST, inference=replace(_CHECK_REQUEST.inference, model=model)
            ),
            response_model=_CheckDecision,
        )


def hosted_providers_in_use(settings: Settings, config: RuntimeConfig) -> set[str]:
    """
    The providers whose calls fail without an API key in this
    configuration: the planner's failover provider if set, and each LLM
    role's provider unless keyless. Not the internal calls' provider (judges,
    summarization, memory extraction): without its key they run on the local
    model. Checked at startup (EncryptedCredentialStore.check_startup) for a
    warning.
    """

    names = {config.llm_routing.provider, config.llm_query.provider}
    if settings.llm.PLANNER_FAILOVER_PROVIDER:
        names.add(settings.llm.PLANNER_FAILOVER_PROVIDER)
    return {name for name in names if settings.llm.provider(name).needs_key}


def llm_http_timeouts(settings: Settings, provider: str) -> LLMHTTPTimeouts:
    """A provider's per-call transport timeouts: its spec's, else LLM_HTTP_*_TIMEOUT_S."""

    own = settings.llm.provider(provider).http
    return LLMHTTPTimeouts(
        connect_s=own.connect_s or settings.llm.LLM_HTTP_CONNECT_TIMEOUT_S,
        read_s=own.read_s or settings.llm.LLM_HTTP_READ_TIMEOUT_S,
        stream_idle_s=own.stream_idle_s or settings.llm.LLM_HTTP_STREAM_IDLE_TIMEOUT_S,
    )


def build_llm_resolver(
    *,
    settings: Settings,
    credentials: CredentialStore | None = None,
) -> LLMResolver:
    """
    ``credentials``: the application's shared store (ClientContainer).
    Omitted (scripts, the one-off API dependency), one is built here.
    Raises ClientConfigurationError for a provider whose adapter is unknown
    or doesn't take its options, or whose validate_url isn't on its host, so
    startup stops there.
    """

    store = credentials if credentials is not None else build_credential_store(settings=settings)
    llm = settings.llm

    def model_outputs(provider: str) -> Mapping[str, StructuredOutputMode]:
        return llm_spec().entry(provider).model_structured_outputs()

    check_adapters(llm.LLM_PROVIDERS, llm.adapter_options_for, model_outputs)
    for name, spec in llm.LLM_PROVIDERS.items():
        # Again with the URL in use: an env var (base_url_env) may replace it.
        try:
            check_validate_url(spec.label, spec.validate_url, llm.base_url_for(name))
        except ValueError as exc:
            raise ClientConfigurationError(message=f"LLM provider {name!r}: {exc}") from None

    def client(provider: str, model: str) -> LLMClient:
        return build_client(
            AdapterContext(
                provider=provider,
                spec=llm.provider(provider),
                model=model,
                base_url=llm.base_url_for(provider),
                credentials=store,
                timeouts=llm_http_timeouts(settings, provider),
                options=llm.adapter_options_for(provider),
                model_structured_outputs=model_outputs(provider),
            )
        )

    internal = llm.internal_provider
    hosted = client(internal, llm.default_model_for(internal))
    local = client(LOCAL_PROVIDER, llm.default_model_for(LOCAL_PROVIDER))
    return LLMResolver(
        clients={internal: hosted, LOCAL_PROVIDER: local},
        default_provider=internal,
        client_factory=client,
        # Judges, summarization, memory extraction: the hosted provider with
        # a usable key, else (or when it can't answer) the local model.
        internal=InternalLLMClient(hosted=hosted, local=local, keys=store),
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

    def sendable_reasoning_effort(self, role_config: LLMRoleConfig) -> ReasoningEffort | None:
        """
        The role's reasoning_effort when its model takes that value
        (LLM_MODEL_CATALOG: supports_reasoning_effort and reasoning_efforts),
        else None: nothing is sent, so a model the catalog doesn't list, or
        a *-non-reasoning one, never gets the parameter. The default effort
        is set earlier, when the turn's roles are resolved (UserRoleResolver).
        """

        return sendable_reasoning_effort(
            self._catalog, role_config.provider, role_config.model, role_config.reasoning_effort
        )

    def role_config(self, role: LLMRoleEnum) -> LLMRoleConfig:
        config = self._config()
        return config.llm_routing if role is LLMRoleEnum.ROUTING else config.llm_query

    def get(self, role: LLMRoleEnum) -> LLMClient:
        return self.client_for(self.role_config(role))

    def client_for(self, role_config: LLMRoleConfig) -> LLMClient:
        return self._resolver.client_for(role_config.provider, role_config.model)


class RoleBoundLLMClient(LLMClient):
    """
    The LLMClient the planner (routing) and the agents (query) are given.

    Each call resolves the role (RoleLLMResolver) and delegates to that
    client's own generate()/stream(), which do the metrics, token usage and
    span, so nothing is counted twice. The request is bound to the role:
    its model, its temperature when set, its max_tokens as a cap (the
    smaller of the caller's and the role's), its reasoning_effort when the
    model takes that value (otherwise none is sent), and the role name in metadata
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
                reasoning_effort=self._roles.sendable_reasoning_effort(role_config),
            ),
            metadata={**request.metadata, LLM_ROLE_METADATA_KEY: self._role.value},
        )
