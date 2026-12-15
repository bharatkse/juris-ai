"""
Provider wiring (wiring/factories/llm_resolver.py): the credential store
the hosted clients share, a client per LLM role's (provider, model) built on
first use and pooled, the role bound to every call from the turn's pinned
runtime config, and the providers checked for a key at startup.
"""

from __future__ import annotations

import base64
import os
from collections.abc import Iterator

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import SecretStr

from adapters.clients.llm.base import LLM_ROLE_METADATA_KEY, LLMClient
from adapters.clients.llm.groq import GroqClient
from adapters.clients.llm.xai import XAIClient
from adapters.clients.resolver import LLMResolver
from config import AppSettings, LLMSettings, Settings
from config.model_catalog import default_model_catalog
from config.security import SecuritySettings
from core.dto.clients.llm import LLMMessageDTO, LLMRequestDTO, LLMResponseDTO
from core.dto.inference import LLMInferenceConfig
from core.enums import EnvironmentEnum, LLMProviderEnum, MessageRoleEnum
from core.exceptions.client import ClientConfigurationError
from core.exceptions.credentials import CredentialStorageConfigError
from core.llm_roles import LLMRoleConfig, LLMRoleEnum
from core.runtime_config import (
    RuntimeConfig,
    install_runtime_config_provider,
    runtime_config_scope,
)
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore
from wiring.factories.llm_resolver import (
    ResolverProviderProber,
    RoleBoundLLMClient,
    RoleLLMResolver,
    build_credential_store,
    build_llm_resolver,
    build_transport_keyring,
    hosted_providers_in_use,
)

CATALOG = default_model_catalog()


def _settings(**llm: object) -> Settings:
    return Settings(
        app=AppSettings(ENVIRONMENT=EnvironmentEnum.TESTING),
        security=SecuritySettings(
            JWT_SECRET_KEY=SecretStr("jwt"),
            LLM_CREDENTIALS_MASTER_KEY=SecretStr(base64.b64encode(os.urandom(32)).decode()),
        ),
        llm=LLMSettings(**llm),
    )


def _config(*, routing: LLMRoleConfig | None = None, query: LLMRoleConfig | None = None):
    defaults = RuntimeConfig()
    return RuntimeConfig(
        llm_routing=routing or defaults.llm_routing,
        llm_query=query or defaults.llm_query,
    )


# --- The client pool -------------------------------------------------------------


def test_no_xai_client_is_built_until_a_role_names_it() -> None:
    resolver = build_llm_resolver(settings=_settings(), credentials=StaticCredentialStore())

    assert not resolver.supports(LLMProviderEnum.XAI)
    assert resolver._pool == {}


def test_an_xai_role_gets_a_client_built_once_and_sharing_the_store() -> None:
    store = StaticCredentialStore()
    resolver = build_llm_resolver(settings=_settings(), credentials=store)

    client = resolver.client_for(LLMProviderEnum.XAI, "grok-4.7")

    assert isinstance(client, XAIClient)
    assert client.model == "grok-4.7"
    assert client._credentials is store
    assert resolver.client_for(LLMProviderEnum.XAI, "grok-4.7") is client
    assert resolver.client_for(LLMProviderEnum.XAI, "grok-4.6") is not client


def test_groq_s_default_model_is_the_static_client_and_another_model_is_pooled() -> None:
    resolver = build_llm_resolver(settings=_settings(), credentials=StaticCredentialStore())
    static = resolver.get(LLMProviderEnum.GROQ)

    assert resolver.client_for(LLMProviderEnum.GROQ, static.model) is static
    other = resolver.client_for(LLMProviderEnum.GROQ, "openai/gpt-oss-20b")
    assert isinstance(other, GroqClient)
    assert other is not static
    assert other.model == "openai/gpt-oss-20b"


def test_any_local_model_is_served_by_the_one_local_client() -> None:
    """Ollama takes the model per call (the role sends it as inference.model)."""

    resolver = build_llm_resolver(settings=_settings(), credentials=StaticCredentialStore())

    local = resolver.get(LLMProviderEnum.LOCAL)
    assert resolver.client_for(LLMProviderEnum.LOCAL, "qwen3:4b") is local


def test_without_a_factory_an_unserved_model_is_a_configuration_error() -> None:
    resolver = LLMResolver(clients={}, default_provider=LLMProviderEnum.GROQ)

    with pytest.raises(ClientConfigurationError):
        resolver.client_for(LLMProviderEnum.XAI, "grok-4.7")


async def test_pooled_clients_are_closed_with_the_resolver() -> None:
    resolver = build_llm_resolver(settings=_settings(), credentials=StaticCredentialStore())
    pooled = resolver.client_for(LLMProviderEnum.XAI, "grok-4.7")
    closed: list[LLMClient] = []

    async def aclose() -> None:
        closed.append(pooled)

    pooled.aclose = aclose  # type: ignore[method-assign]
    await resolver.aclose()

    assert closed == [pooled]


# --- Roles ----------------------------------------------------------------------


def test_routing_and_query_on_the_same_provider_and_model_share_a_client() -> None:
    resolver = build_llm_resolver(settings=_settings(), credentials=StaticCredentialStore())
    same = LLMRoleConfig(provider="xai", model="grok-4.7")
    roles = RoleLLMResolver(
        resolver=resolver, catalog=CATALOG, config=lambda: _config(routing=same, query=same)
    )

    assert roles.get(LLMRoleEnum.ROUTING) is roles.get(LLMRoleEnum.QUERY)


def test_routing_and_query_on_different_models_get_different_clients() -> None:
    resolver = build_llm_resolver(settings=_settings(), credentials=StaticCredentialStore())
    roles = RoleLLMResolver(
        resolver=resolver,
        catalog=CATALOG,
        config=lambda: _config(
            routing=LLMRoleConfig(provider="xai", model="grok-4.20-0309-non-reasoning"),
            query=LLMRoleConfig(provider="xai", model="grok-4.7"),
        ),
    )

    assert roles.get(LLMRoleEnum.ROUTING).model == "grok-4.20-0309-non-reasoning"
    assert roles.get(LLMRoleEnum.QUERY).model == "grok-4.7"


class _Recording(LLMClient):
    def __init__(self, model: str) -> None:
        self._model = model
        self.requests: list[LLMRequestDTO] = []

    @property
    def provider(self) -> str:
        return "groq"

    @property
    def model(self) -> str:
        return self._model

    async def _generate(self, *, request: LLMRequestDTO) -> LLMResponseDTO:
        self.requests.append(request)
        return LLMResponseDTO(content="ok", provider="groq", model=self._model)

    async def stream(self, *, request):  # pragma: no cover - unused
        raise NotImplementedError
        yield


def _bound(config: RuntimeConfig, role: LLMRoleEnum = LLMRoleEnum.QUERY):
    clients: dict[tuple[str, str], _Recording] = {}

    class _Resolver:
        def client_for(self, provider: LLMProviderEnum, model: str) -> _Recording:
            return clients.setdefault((provider.value, model), _Recording(model))

    roles = RoleLLMResolver(resolver=_Resolver(), catalog=CATALOG, config=lambda: config)  # type: ignore[arg-type]
    return RoleBoundLLMClient(resolver=roles, role=role), clients


def _request(**inference: object) -> LLMRequestDTO:
    return LLMRequestDTO(
        messages=(LLMMessageDTO(role=MessageRoleEnum.USER, content="hi"),),
        inference=LLMInferenceConfig(**inference),
        metadata={"trace": "t"},
    )


async def test_a_call_is_bound_to_the_role_s_model_temperature_and_token_cap() -> None:
    role = LLMRoleConfig(provider="groq", model="m1", temperature=0.1, max_tokens=500)
    client, clients = _bound(_config(query=role))

    await client.generate(request=_request(temperature=0.7, max_output_tokens=2000))
    await client.generate(request=_request(max_output_tokens=200))
    await client.generate(request=_request())

    sent = clients[("groq", "m1")].requests
    assert [r.inference.model for r in sent] == ["m1", "m1", "m1"]
    assert [r.inference.temperature for r in sent] == [0.1, 0.1, 0.1]
    # The role's max_tokens caps the caller's; the smaller applies.
    assert [r.inference.max_output_tokens for r in sent] == [500, 200, 500]
    assert sent[0].metadata == {"trace": "t", LLM_ROLE_METADATA_KEY: "query"}


async def test_a_role_without_temperature_or_cap_keeps_the_caller_s() -> None:
    client, clients = _bound(_config(query=LLMRoleConfig(provider="groq", model="m1")))

    await client.generate(request=_request(temperature=0.3, max_output_tokens=900))

    sent = clients[("groq", "m1")].requests[0]
    assert (sent.inference.temperature, sent.inference.max_output_tokens) == (0.3, 900)


def test_the_bound_client_reports_the_current_role() -> None:
    client, _ = _bound(
        _config(routing=LLMRoleConfig(provider="xai", model="grok-4.7")), role=LLMRoleEnum.ROUTING
    )

    assert (client.provider, client.model) == ("xai", "grok-4.7")
    assert "routing" in repr(client)


@pytest.fixture
def live_config() -> Iterator[dict[str, RuntimeConfig]]:
    """The runtime settings service's current config, changeable by a test."""

    live = {"config": _config(query=LLMRoleConfig(provider="groq", model="before"))}
    install_runtime_config_provider(lambda: live["config"])
    try:
        yield live
    finally:
        install_runtime_config_provider(None)


async def test_a_role_changed_mid_turn_applies_from_the_next_turn(
    live_config: dict[str, RuntimeConfig],
) -> None:
    seen: list[str] = []

    class _Resolver:
        def client_for(self, provider: LLMProviderEnum, model: str) -> _Recording:
            seen.append(model)
            return _Recording(model)

    client = RoleBoundLLMClient(
        resolver=RoleLLMResolver(resolver=_Resolver(), catalog=CATALOG),  # type: ignore[arg-type]
        role=LLMRoleEnum.QUERY,
    )

    with runtime_config_scope(live_config["config"]):
        await client.generate(request=_request())
        live_config["config"] = _config(query=LLMRoleConfig(provider="groq", model="after"))
        await client.generate(request=_request())
    await client.generate(request=_request())

    assert seen == ["before", "before", "after"]


# --- Startup ----------------------------------------------------------------------


def test_the_store_seals_with_the_configured_master_key_and_reads_env() -> None:
    store = build_credential_store(settings=_settings(XAI_API_KEY=SecretStr("xai-env")))

    assert store._cipher is not None
    assert store._cipher.current_version == 1
    assert LLMProviderEnum.XAI in store._env_keys


def test_groq_the_planner_failover_and_each_hosted_role_need_a_key() -> None:
    local_roles = _config(query=LLMRoleConfig(provider="local", model="qwen3:8b"))
    xai_query = _config(query=LLMRoleConfig(provider="xai", model="grok-4.7"))

    assert hosted_providers_in_use(_settings(PLANNER_FAILOVER_PROVIDER=""), local_roles) == {
        LLMProviderEnum.GROQ
    }
    assert hosted_providers_in_use(_settings(PLANNER_FAILOVER_PROVIDER="groq"), xai_query) == {
        LLMProviderEnum.GROQ,
        LLMProviderEnum.XAI,
    }


@pytest.mark.parametrize(
    ("role", "sent"),
    [
        # A reasoning model that takes the parameter gets the role's effort.
        (LLMRoleConfig(provider="xai", model="grok-4.7", reasoning_effort="low"), "low"),
        (
            LLMRoleConfig(provider="groq", model="openai/gpt-oss-20b", reasoning_effort="high"),
            "high",
        ),
        # Unset: the provider's default.
        (LLMRoleConfig(provider="xai", model="grok-4.7"), None),
        # xAI doesn't document it for grok-4.20-0309-reasoning, nor any
        # non-reasoning model: never sent.
        (
            LLMRoleConfig(provider="xai", model="grok-4.20-0309-reasoning", reasoning_effort="low"),
            None,
        ),
        (
            LLMRoleConfig(
                provider="xai", model="grok-4.20-0309-non-reasoning", reasoning_effort="low"
            ),
            None,
        ),
        (LLMRoleConfig(provider="local", model="qwen3:8b", reasoning_effort="low"), None),
    ],
)
async def test_reasoning_effort_is_sent_only_to_a_model_that_takes_it(
    role: LLMRoleConfig, sent: str | None
) -> None:
    client, clients = _bound(_config(query=role))

    # The caller's own effort never leaks past the role either.
    await client.generate(request=_request(reasoning_effort="medium"))

    assert clients[(role.provider, role.model)].requests[0].inference.reasoning_effort == sent


# --- Admin key tests and the transport key ---------------------------------------


@pytest.mark.parametrize(
    ("provider", "client_type"),
    [(LLMProviderEnum.GROQ, GroqClient), (LLMProviderEnum.XAI, XAIClient)],
)
async def test_a_key_test_probes_the_provider_s_pooled_client(
    monkeypatch: pytest.MonkeyPatch, provider: LLMProviderEnum, client_type: type
) -> None:
    probed: list[LLMClient] = []

    async def probe(self) -> None:
        probed.append(self)

    monkeypatch.setattr(client_type, "probe", probe)
    settings = _settings()
    resolver = build_llm_resolver(settings=settings, credentials=StaticCredentialStore())
    prober = ResolverProviderProber(resolver=resolver, settings=settings)

    await prober.probe(provider)
    await prober.probe(provider)

    assert len(probed) == 2
    assert probed[0] is probed[1]  # built (xai) or static (groq) once, then reused
    assert isinstance(probed[0], client_type)


async def test_the_local_provider_has_no_key_test() -> None:
    settings = _settings()
    prober = ResolverProviderProber(
        resolver=build_llm_resolver(settings=settings, credentials=StaticCredentialStore()),
        settings=settings,
    )
    with pytest.raises(ClientConfigurationError):
        await prober.probe(LLMProviderEnum.LOCAL)


def _security(**overrides: object) -> Settings:
    return Settings(
        app=AppSettings(ENVIRONMENT=EnvironmentEnum.TESTING),
        security=SecuritySettings(JWT_SECRET_KEY=SecretStr("jwt"), **overrides),
    )


def test_no_transport_key_means_keys_cannot_be_set_from_the_ui() -> None:
    assert build_transport_keyring(settings=_security()) is None


def test_a_transport_key_that_is_not_rsa_3072_stops_startup() -> None:
    small = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = small.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()

    with pytest.raises(CredentialStorageConfigError, match="at least 3072 bits"):
        build_transport_keyring(settings=_security(CREDENTIAL_TRANSPORT_PRIVATE_KEY=SecretStr(pem)))


def test_a_transport_key_from_env_may_use_escaped_newlines() -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()

    keyring = build_transport_keyring(
        settings=_security(
            CREDENTIAL_TRANSPORT_PRIVATE_KEY=SecretStr(pem.replace("\n", "\\n")),
            CREDENTIAL_TRANSPORT_KID="t7",
        )
    )

    assert keyring is not None
    assert keyring.current_kid == "t7"
