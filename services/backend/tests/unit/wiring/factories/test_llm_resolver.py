"""
Provider wiring (wiring/factories/llm_resolver.py): the credential store
the hosted clients share, a client per LLM role's (provider, model) built on
first use and pooled, the role bound to every call from the turn's pinned
runtime config, and the providers checked for a key at startup.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock

import pytest
from pydantic import SecretStr

from adapters.clients.llm.anthropic import AnthropicClient
from adapters.clients.llm.base import LLM_ROLE_METADATA_KEY, LLMClient
from adapters.clients.llm.groq import GroqClient
from adapters.clients.llm.http_timeouts import LLMHTTPTimeouts
from adapters.clients.llm.xai import XAIClient
from adapters.clients.resolver import LLMResolver
from application.services.user_llm_settings import UserRoleResolver
from config import AppSettings, LLMSettings, Settings
from config.llm_providers import default_llm_providers
from config.model_catalog import default_model_catalog
from config.security import SecuritySettings
from core.dto.clients.llm import LLMMessageDTO, LLMRequestDTO, LLMResponseDTO
from core.dto.inference import LLMInferenceConfig
from core.enums import EnvironmentEnum, LLMProviderEnum, MessageRoleEnum
from core.exceptions.client import ClientConfigurationError, ClientConnectionError
from core.llm_models import ListedModel, ModelNotListedError
from core.llm_roles import LLMRoleConfig, LLMRoleEnum
from core.runtime_config import (
    RuntimeConfig,
    install_runtime_config_provider,
    runtime_config_scope,
)
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore
from wiring.factories import llm_resolver as llm_resolver_module
from wiring.factories.executor import agent_budget_for, turn_deadline_for
from wiring.factories.llm_resolver import (
    ResolverModelChecker,
    RoleBoundLLMClient,
    RoleLLMResolver,
    build_credential_store,
    build_llm_resolver,
    build_storage_cipher,
    build_transport_key,
    hosted_providers_in_use,
    llm_http_timeouts,
)
from wiring.factories.planner import planner_timeout_s

CATALOG = default_model_catalog()


def _settings(**llm: object) -> Settings:
    return Settings(
        app=AppSettings(ENVIRONMENT=EnvironmentEnum.TESTING),
        security=SecuritySettings(JWT_SECRET_KEY=SecretStr("jwt-secret-for-resolver-tests")),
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


def test_the_store_and_the_transport_key_derive_from_the_app_secret() -> None:
    # GROQ_API_KEY pinned unset: the DB suites read the developer's .env.
    settings = _settings(XAI_API_KEY=SecretStr("xai-env"), GROQ_API_KEY=None)
    store = build_credential_store(settings=settings)

    sealed = store.seal(LLMProviderEnum.XAI, SecretStr("xai-0123456789"))
    # Another store (another worker) with the same app secret opens it.
    assert build_storage_cipher(settings=settings).decrypt("xai", sealed) == b"xai-0123456789"
    assert store.has_env_key(LLMProviderEnum.XAI)
    assert not store.has_env_key(LLMProviderEnum.GROQ)
    # The same secret gives every worker the same transport key.
    assert build_transport_key(settings=settings).kid == build_transport_key(settings=settings).kid


def test_the_planner_failover_and_each_hosted_role_need_a_key() -> None:
    local_roles = _config(
        routing=LLMRoleConfig(provider="local", model="qwen3:8b"),
        query=LLMRoleConfig(provider="local", model="qwen3:8b"),
    )
    xai_query = _config(query=LLMRoleConfig(provider="xai", model="grok-4.7"))

    # Internal calls run on the local model without a Groq key: none needed.
    assert hosted_providers_in_use(_settings(PLANNER_FAILOVER_PROVIDER=""), local_roles) == set()
    assert hosted_providers_in_use(_settings(PLANNER_FAILOVER_PROVIDER="groq"), xai_query) == {
        LLMProviderEnum.GROQ,
        LLMProviderEnum.XAI,
    }


# --- Per-provider timeouts -------------------------------------------------------


def test_the_planner_timeout_is_the_routing_provider_s_unless_set_explicitly() -> None:
    providers = _settings().llm.LLM_PROVIDERS
    local = _config(routing=LLMRoleConfig(provider="local", model="qwen3:8b"))
    groq = _config(routing=LLMRoleConfig(provider="groq", model="openai/gpt-oss-120b"))

    assert planner_timeout_s(local, providers) == 120.0
    assert planner_timeout_s(groq, providers) == 30.0
    pinned = RuntimeConfig(llm_routing=local.llm_routing, planner_timeout_s=45.0)
    assert planner_timeout_s(pinned, providers) == 45.0


def test_an_explicit_planner_timeout_replaces_local_s_only() -> None:
    """PLANNER_TIMEOUT_S=45 once let grok-4.7 plan for 19 s of a 60 s turn (trace 8ea8df88)."""

    providers = _settings().llm.LLM_PROVIDERS
    for provider, model in (("groq", "openai/gpt-oss-120b"), ("xai", "grok-4.7")):
        hosted = RuntimeConfig(
            llm_routing=LLMRoleConfig(provider=provider, model=model), planner_timeout_s=45.0
        )
        assert planner_timeout_s(hosted, providers) == 30.0


def test_an_unset_planner_timeout_is_not_an_explicit_one() -> None:
    assert LLMSettings().PLANNER_TIMEOUT_S is None
    assert LLMSettings(PLANNER_TIMEOUT_S=45.0).PLANNER_TIMEOUT_S == 45.0


@pytest.mark.parametrize(
    ("provider", "model", "seconds"),
    [
        ("local", "qwen3:8b", 300.0),
        ("groq", "openai/gpt-oss-120b", 50.0),
        ("xai", "grok-4.7", 90.0),
    ],
)
def test_the_agent_budget_is_the_answer_provider_s(
    provider: str, model: str, seconds: float
) -> None:
    budget = agent_budget_for(_settings().llm.LLM_PROVIDERS)
    config = _config(query=LLMRoleConfig(provider=provider, model=model))

    with runtime_config_scope(config):
        assert budget().max_execution_time_seconds == seconds


class _Internal:
    """InternalLLMClient's route(): Groq with a usable key, else local."""

    def __init__(self, provider: str) -> None:
        self._client = MagicMock(provider=provider)

    async def route(self):
        return self._client


GROQ_ROLE = LLMRoleConfig(provider="groq", model="openai/gpt-oss-120b")
LOCAL_ROLE = LLMRoleConfig(provider="local", model="qwen3:8b")


@pytest.mark.parametrize(
    ("routing", "query", "internal", "seconds"),
    [
        # Any role on the local model: local's 300 s.
        (LOCAL_ROLE, LOCAL_ROLE, "groq", 300.0),
        (GROQ_ROLE, LOCAL_ROLE, "groq", 300.0),
        (LOCAL_ROLE, GROQ_ROLE, "groq", 300.0),
        # Both roles hosted and the judges on Groq: 90 s.
        (GROQ_ROLE, GROQ_ROLE, "groq", 90.0),
        # Both roles hosted but the judges local (no usable Groq key): 300 s.
        (GROQ_ROLE, GROQ_ROLE, "local", 300.0),
    ],
)
async def test_the_turn_deadline_is_the_longest_of_the_turn_s_providers(
    routing: LLMRoleConfig, query: LLMRoleConfig, internal: str, seconds: float
) -> None:
    deadline = turn_deadline_for(_settings().llm.LLM_PROVIDERS, _Internal(internal))

    assert await deadline(_config(routing=routing, query=query)) == seconds


async def test_an_explicit_turn_deadline_overrides_every_provider() -> None:
    deadline = turn_deadline_for(_settings().llm.LLM_PROVIDERS, _Internal("local"))
    config = dataclasses.replace(_config(routing=LOCAL_ROLE), turn_deadline_s=45.0)

    assert await deadline(config) == 45.0


@pytest.mark.parametrize(
    ("role", "sent"),
    [
        # A reasoning model that takes the parameter gets the role's effort.
        (LLMRoleConfig(provider="xai", model="grok-4.7", reasoning_effort="low"), "low"),
        (
            LLMRoleConfig(provider="groq", model="openai/gpt-oss-20b", reasoning_effort="high"),
            "high",
        ),
        # Unset at send time: nothing is added here. The default ("low") is
        # set when the turn's roles are resolved (UserRoleResolver), below.
        (LLMRoleConfig(provider="xai", model="grok-4.7"), None),
        # A value the model doesn't accept is not sent: grok-4.3 takes
        # none|low|medium (docs.grok.com/docs/guides/reasoning).
        (LLMRoleConfig(provider="xai", model="grok-4.3", reasoning_effort="high"), None),
        (LLMRoleConfig(provider="xai", model="grok-4.3", reasoning_effort="medium"), "medium"),
        # A model the catalog doesn't list: never sent.
        (LLMRoleConfig(provider="xai", model="grok-9-unlisted", reasoning_effort="low"), None),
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


def _resolver() -> UserRoleResolver:
    return UserRoleResolver(
        keys=MagicMock(),
        catalog=MagicMock(),
        providers=default_llm_providers(),
        model_capabilities=default_model_catalog(),
    )


@pytest.mark.parametrize(
    ("model", "sent"),
    [("grok-4.7", "low"), ("grok-4.3", "low"), ("openai/gpt-oss-120b", "low")],
)
async def test_a_reasoning_model_with_no_effort_set_is_sent_low(model: str, sent: str) -> None:
    provider = "groq" if model.startswith("openai/") else "xai"
    resolved = _resolver().with_default_effort(LLMRoleConfig(provider=provider, model=model))
    assert resolved.reasoning_effort == "low"

    client, clients = _bound(_config(query=resolved))
    await client.generate(request=_request())

    assert clients[(provider, model)].requests[0].inference.reasoning_effort == sent


async def test_an_explicit_effort_is_kept() -> None:
    role = LLMRoleConfig(provider="xai", model="grok-4.7", reasoning_effort="high")
    resolved = _resolver().with_default_effort(role)
    assert resolved is role

    client, clients = _bound(_config(query=resolved))
    await client.generate(request=_request())

    assert clients[("xai", "grok-4.7")].requests[0].inference.reasoning_effort == "high"


@pytest.mark.parametrize(
    ("provider", "model"),
    [
        ("xai", "grok-4.20-0309-non-reasoning"),
        ("xai", "grok-4.20-0309-reasoning"),
        ("local", "qwen3:8b"),
    ],
)
async def test_a_model_that_takes_no_effort_gets_no_default_and_sends_none(
    provider: str, model: str
) -> None:
    resolved = _resolver().with_default_effort(LLMRoleConfig(provider=provider, model=model))
    assert resolved.reasoning_effort is None

    client, clients = _bound(_config(query=resolved))
    await client.generate(request=_request(reasoning_effort="medium"))

    assert clients[(provider, model)].requests[0].inference.reasoning_effort is None


def test_the_hosted_clients_get_the_configured_transport_timeouts() -> None:
    settings = _settings(
        LLM_HTTP_CONNECT_TIMEOUT_S=4.0,
        LLM_HTTP_READ_TIMEOUT_S=60.0,
        LLM_HTTP_STREAM_IDLE_TIMEOUT_S=20.0,
    )
    expected = LLMHTTPTimeouts(connect_s=4.0, read_s=60.0, stream_idle_s=20.0)
    assert llm_http_timeouts(settings) == expected

    resolver = build_llm_resolver(settings=settings, credentials=StaticCredentialStore())
    groq = resolver.client_for(LLMProviderEnum.GROQ, "openai/gpt-oss-120b")
    xai = resolver.client_for(LLMProviderEnum.XAI, "grok-4.7")
    assert groq._timeouts == expected
    assert xai._timeouts == expected


def test_an_anthropic_role_gets_an_anthropic_client_with_the_settings() -> None:
    store = StaticCredentialStore()
    settings = _settings(ANTHROPIC_BASE_URL="https://proxy.example", ANTHROPIC_PROMPT_CACHING=True)
    resolver = build_llm_resolver(settings=settings, credentials=store)

    client = resolver.client_for(LLMProviderEnum.ANTHROPIC, "claude-sonnet-5-6")

    assert isinstance(client, AnthropicClient)
    assert client.model == "claude-sonnet-5-6"
    assert client._credentials is store
    assert str(client._http.base_url).rstrip("/") == "https://proxy.example"
    assert client._caching() is True
    assert client._timeouts == llm_http_timeouts(settings)


async def test_anthropic_s_model_list_is_narrowed_to_the_catalog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def list_models(self: LLMClient) -> list[ListedModel]:
        return [
            ListedModel(model="claude-sonnet-5-6"),
            ListedModel(model="claude-3-haiku-20240307"),
            ListedModel(model="claude-haiku-5-5"),
        ]

    monkeypatch.setattr(AnthropicClient, "list_models", list_models)
    settings = _settings()
    resolver = build_llm_resolver(settings=settings, credentials=StaticCredentialStore())
    checker = ResolverModelChecker(
        resolver=resolver, settings=settings, local_base_url=lambda: None
    )

    listed = await checker.list_models(LLMProviderEnum.ANTHROPIC)

    assert [item.model for item in listed] == ["claude-sonnet-5-6", "claude-haiku-5-5"]


def test_the_credential_store_reads_the_anthropic_env_key() -> None:
    store = build_credential_store(settings=_settings(ANTHROPIC_API_KEY="sk-ant-env"))
    assert store._env_keys[LLMProviderEnum.ANTHROPIC].get_secret_value() == "sk-ant-env"


def test_the_default_transport_timeouts() -> None:
    assert llm_http_timeouts(_settings()) == LLMHTTPTimeouts(
        connect_s=10.0, read_s=90.0, stream_idle_s=30.0
    )


# --- Key tests and model checks --------------------------------------------------


@pytest.mark.parametrize(
    ("provider", "client_type"),
    [(LLMProviderEnum.GROQ, GroqClient), (LLMProviderEnum.XAI, XAIClient)],
)
async def test_a_key_test_lists_models_with_the_provider_s_pooled_client(
    monkeypatch: pytest.MonkeyPatch, provider: LLMProviderEnum, client_type: type
) -> None:
    listed: list[LLMClient] = []

    async def list_models(self: LLMClient) -> list[ListedModel]:
        listed.append(self)
        return [ListedModel(model="m")]

    monkeypatch.setattr(client_type, "list_models", list_models)
    settings = _settings()
    resolver = build_llm_resolver(settings=settings, credentials=StaticCredentialStore())
    checker = ResolverModelChecker(
        resolver=resolver, settings=settings, local_base_url=lambda: None
    )

    assert await checker.list_models(provider) == [ListedModel(model="m")]
    await checker.list_models(provider)

    assert listed[0] is listed[1]  # built (xai) or static (groq) once, then reused
    assert isinstance(listed[0], client_type)


async def test_the_local_model_list_is_the_ollama_servers_with_no_dates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[str, float]] = []

    async def list_ollama_models(*, base_url: str, timeout_seconds: float) -> list[str]:
        seen.append((base_url, timeout_seconds))
        return ["qwen3:8b", "llama3.2:3b"]

    monkeypatch.setattr(llm_resolver_module, "list_ollama_models", list_ollama_models)
    settings = _settings()
    checker = ResolverModelChecker(
        resolver=build_llm_resolver(settings=settings, credentials=StaticCredentialStore()),
        settings=settings,
        local_base_url=lambda: "http://ollama:11434",
    )

    assert await checker.list_models(LLMProviderEnum.LOCAL) == [
        ListedModel(model="qwen3:8b"),
        ListedModel(model="llama3.2:3b"),
    ]
    assert seen == [("http://ollama:11434", settings.llm.LLM_PROVIDERS["local"].check_timeout_s)]


caps: list[int | None] = []


def _checker(
    monkeypatch: pytest.MonkeyPatch, *, listed: set[str]
) -> tuple[ResolverModelChecker, list[Any]]:
    calls: list[Any] = []
    caps.clear()

    async def list_models(self: LLMClient) -> list[ListedModel]:
        return [ListedModel(model=name) for name in sorted(listed)]

    async def generate_structured(self: LLMClient, *, request: Any, response_model: Any) -> Any:
        calls.append((self.provider, request.inference.model, response_model.__name__))
        caps.append(request.inference.max_output_tokens)
        return response_model(ok=True)

    monkeypatch.setattr(GroqClient, "list_models", list_models)
    monkeypatch.setattr(LLMClient, "generate_structured", generate_structured)
    settings = _settings()
    checker = ResolverModelChecker(
        resolver=build_llm_resolver(settings=settings, credentials=StaticCredentialStore()),
        settings=settings,
        local_base_url=lambda: None,
    )
    return checker, calls


async def test_a_check_lists_the_model_then_asks_one_structured_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checker, calls = _checker(monkeypatch, listed={"openai/gpt-oss-20b"})

    await checker.check(LLMProviderEnum.GROQ, "openai/gpt-oss-20b")

    assert calls == [("groq", "openai/gpt-oss-20b", "_CheckDecision")]


async def test_a_check_leaves_a_reasoning_model_room_to_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Groq counts gpt-oss's reasoning toward max_tokens: a 64-token cap
    cut the JSON off (400) and marked a working model failed."""

    checker, _ = _checker(monkeypatch, listed={"openai/gpt-oss-120b"})

    await checker.check(LLMProviderEnum.GROQ, "openai/gpt-oss-120b")

    assert caps and all(cap is not None and cap >= 512 for cap in caps)


async def test_a_model_the_provider_does_not_list_fails_before_any_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checker, calls = _checker(monkeypatch, listed={"other"})

    with pytest.raises(ModelNotListedError):
        await checker.check(LLMProviderEnum.GROQ, "openai/gpt-oss-20b")
    assert calls == []


async def test_a_local_check_with_no_server_configured_is_a_connection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checker, calls = _checker(monkeypatch, listed=set())

    with pytest.raises(ClientConnectionError):
        await checker.check(LLMProviderEnum.LOCAL, "qwen3:8b")
    assert calls == []
