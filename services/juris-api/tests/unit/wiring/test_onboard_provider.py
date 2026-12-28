"""
Onboarding a provider with a spec entry and an env var, no code: a made-up
OpenAI-compatible "acme" is added to a copy of llm_providers.yaml, and the
app's own objects (settings, resolver, model sync, services, routes) list
it in both catalog APIs, let a user pick it, and send a role's call to it
with its key, whether the key is in the environment or saved in Settings
(no restart). Also: a new model on an existing provider, a second provider
we host ourselves (exempt from the quota), and a provider with an API of its
own (one adapter file and one spec entry).
"""

from __future__ import annotations

import importlib
import json
import sys
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import pytest_asyncio
import yaml
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import adapters.clients.llm as adapter_package
from adapters.clients.llm import registry
from adapters.credentials.encrypted_store import EncryptedCredentialStore
from adapters.persistence.sqlalchemy.base import Base
from adapters.persistence.sqlalchemy.models.llm_provider_model import LLMProviderModel
from adapters.persistence.sqlalchemy.models.llm_provider_setting import (
    LLMProviderSetting,
    LLMProviderSettingsAuditLog,
)
from adapters.persistence.sqlalchemy.models.llm_provider_sync_state import LLMProviderSyncState
from adapters.persistence.sqlalchemy.models.user_llm_role_setting import UserLLMRoleSetting
from adapters.persistence.sqlalchemy.repositories.llm_provider_model import (
    LLMProviderModelRepository,
    catalog_model,
)
from adapters.security.credential_crypto import TransportKey
from api.dependencies.auth import get_current_user
from api.dependencies.system_settings import (
    get_llm_models_service,
    get_user_llm_settings_service,
    require_settings_admin,
)
from application.services.llm_credentials import LLMCredentialService
from application.services.llm_model_sync import LLMModelSyncService
from application.services.llm_models import LLMModelsService
from application.services.system_settings import WriteRateLimiter
from application.services.user_llm_settings import (
    UserLLMSettingsService,
    UserRolePicks,
    UserRoleResolver,
)
from config.llm_providers import SPEC_FILE, SPEC_FILE_ENV
from config.model_budget import budget_for
from config.settings import Settings, get_settings
from core.exceptions.credentials import LLMCredentialMissingError
from core.llm_models import ModelCatalog
from core.llm_roles import LLMRoleConfig, LLMRoleEnum
from core.quota import counts_toward_quota, quota_exempt_providers
from core.runtime_config import RuntimeConfig
from core.usage import usage_scope
from main import app
from tests.builders.adapters.clients.llm import build_llm_request
from tests.unit.fixtures.adapters.clients.hosted import mock_transport
from tests.unit.fixtures.adapters.credentials import seal_for_transport
from wiring.factories.llm_resolver import (
    ResolverModelChecker,
    RoleBoundLLMClient,
    RoleLLMResolver,
    build_llm_resolver,
    build_storage_cipher,
)

KEY = "acme-secret-key-7777"
MODEL = "acme/large-1"
USER = f"user_{uuid.uuid4().hex}"

# Everything a person adds.
ACME: dict[str, Any] = {
    "id": "acme",
    "label": "Acme AI",
    "adapter": "openai_compatible",
    "base_url": "https://api.acme.test/v1",
    "api_key_env": "ACME_API_KEY",
    "models_url": "https://acme.test/models",
    "default_model": MODEL,
    "hint": "Hosted in Pune.",
    "reasoning_effort_param": "thinking.level",
    "extra_headers": {"X-Acme-Team": "legal"},
    "validate_url": "https://api.acme.test/whoami",
    "models": [
        {
            "id": MODEL,
            "label": "Acme Large",
            "roles": ["query"],
            "reasoning_efforts": ["low", "high"],
            "default_reasoning_effort": "low",
            "input_price_per_mtok": 1.5,
            "output_price_per_mtok": 6.0,
            "context_window": 200000,
            "max_output_tokens": 4096,
        }
    ],
}


def _spec(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *extra: dict[str, Any]) -> None:
    data = yaml.safe_load(SPEC_FILE.read_text())
    data["providers"].extend(extra)
    path = tmp_path / "providers.yaml"
    path.write_text(yaml.safe_dump(data))
    monkeypatch.setenv(SPEC_FILE_ENV, str(path))


class _Acme:
    """The made-up provider's API, recording what it was sent."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/whoami":
            return httpx.Response(200, json={"name": "legal"})
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": MODEL, "created": 1_790_000_000}]})
        message = {"role": "assistant", "content": '{"ok": true}'}
        return httpx.Response(
            200,
            json={
                "model": MODEL,
                "choices": [{"message": message, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
            },
        )


@asynccontextmanager
async def _own_lock(name: str) -> AsyncIterator[bool]:
    yield True


async def _no_sleep(seconds: float) -> None:
    return None


@pytest_asyncio.fixture
async def sessions() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    models = (
        LLMProviderModel,
        LLMProviderSyncState,
        LLMProviderSetting,
        LLMProviderSettingsAuditLog,
        UserLLMRoleSetting,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=[model.__table__ for model in models])
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


class _App:
    """The app's LLM objects as main.py builds them, over ``sessions``."""

    def __init__(
        self,
        settings: Settings,
        sessions: async_sessionmaker[AsyncSession],
        api: Callable[[httpx.Request], httpx.Response] | None = None,
    ) -> None:
        self.settings = settings
        self.sessions = sessions
        self.acme = _Acme()
        self.transport = TransportKey(app_secret=SecretStr("onboard-test-app-secret-0123456789"))
        llm = settings.llm
        self.config = RuntimeConfig(
            llm_routing=LLMRoleConfig(provider="local", model="qwen3:8b"),
            llm_query=LLMRoleConfig(provider="local", model="qwen3:8b"),
            local_model="qwen3:8b",
            llm_user_overrides_enabled=True,
        )
        self.store = EncryptedCredentialStore(
            session_factory=sessions,
            cipher=build_storage_cipher(settings=settings),
            env_keys={
                name: llm.api_key_for(name)
                for name, info in llm.LLM_PROVIDERS.items()
                if info.needs_key
            },
            ttl_seconds=60,
        )
        self.resolver = build_llm_resolver(settings=settings, credentials=self.store)
        mock_transport(self.resolver.client_for("acme", MODEL), api or self.acme)  # type: ignore[arg-type]
        self.roles = UserRoleResolver(
            keys=self.store,
            catalog=self,
            providers=llm.LLM_PROVIDERS,
            model_capabilities=llm.LLM_MODEL_CATALOG,
        )
        checker = ResolverModelChecker(resolver=self.resolver, settings=settings)
        self.sync = LLMModelSyncService(
            session_factory=sessions,
            lister=checker,
            checker=checker,
            lock=SimpleNamespace(hold=_own_lock),  # type: ignore[arg-type]
            providers=llm.LLM_PROVIDERS,
            exclude_patterns=llm.LLM_MODEL_EXCLUDE_PATTERNS,
            on_changed=lambda provider: None,
            sleep=_no_sleep,
        )
        self.lister = checker

    async def catalog(self) -> ModelCatalog:
        async with self.sessions() as session:
            rows = await LLMProviderModelRepository(session=session).list_all()
            return ModelCatalog.of(catalog_model(row) for row in rows)

    def current(self) -> RuntimeConfig:
        return self.config

    def user_settings(self, session: AsyncSession) -> UserLLMSettingsService:
        return UserLLMSettingsService(
            session,
            runtime=self,
            resolver=self.roles,
            picks=UserRolePicks(cache=None),
            limiter=WriteRateLimiter(limit=100, window_seconds=60),
        )

    def credentials(self, session: AsyncSession) -> LLMCredentialService:
        return LLMCredentialService(
            session,
            store=self.store,
            transport=self.transport,
            key_checker=self.lister,
            providers=self.settings.llm.LLM_PROVIDERS,
        )

    async def ask(self) -> str:
        """One answer through the agents' role, set to acme."""

        role = LLMRoleConfig(provider="acme", model=MODEL)
        bound = RoleBoundLLMClient(
            resolver=RoleLLMResolver(
                resolver=self.resolver,
                catalog=self.settings.llm.LLM_MODEL_CATALOG,
                config=lambda: RuntimeConfig(
                    llm_routing=self.config.llm_routing, llm_query=role, local_model="qwen3:8b"
                ),
            ),
            role=LLMRoleEnum.QUERY,
        )
        return (await bound.generate(request=build_llm_request())).content

    def admin_models(self, session: AsyncSession) -> LLMModelsService:
        return LLMModelsService(
            session,
            credentials=self.credentials(session),
            sync=self.sync,
            settings=SimpleNamespace(),  # type: ignore[arg-type]
            resolver=self.roles,
            runtime=self,
            providers=self.settings.llm.LLM_PROVIDERS,
        )


@asynccontextmanager
async def _client(built: _App) -> AsyncIterator[httpx.AsyncClient]:
    async def user_settings() -> AsyncIterator[UserLLMSettingsService]:
        async with built.sessions() as session:
            yield built.user_settings(session)

    async def admin_models() -> AsyncIterator[LLMModelsService]:
        async with built.sessions() as session:
            yield built.admin_models(session)

    user = SimpleNamespace(id=USER)
    overrides: dict[Any, Any] = {
        get_current_user: lambda: user,
        require_settings_admin: lambda: user,
        get_user_llm_settings_service: user_settings,
        get_llm_models_service: admin_models,
    }
    app.dependency_overrides.update(overrides)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://onboard.test"
        ) as client:
            yield client
    finally:
        for dependency in overrides:
            app.dependency_overrides.pop(dependency, None)


@pytest.fixture
def built(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sessions: async_sessionmaker[AsyncSession],
) -> _App:
    _spec(tmp_path, monkeypatch, ACME)
    monkeypatch.setenv("ACME_API_KEY", KEY)
    return _App(Settings(), sessions)


async def _get(client: httpx.AsyncClient, path: str) -> Any:
    response = await client.get(f"/api/v1{path}")
    assert response.status_code == 200, response.text
    assert KEY not in response.text
    return response.json()["data"]


@pytest.mark.asyncio
async def test_a_spec_entry_puts_the_provider_in_both_catalog_apis(built: _App) -> None:
    await built.sync.run("acme")

    async with _client(built) as client:
        admin = await _get(client, "/settings/llm/providers")
        mine = await _get(client, "/me/settings/llm")

    acme = next(item for item in admin if item["provider"] == "acme")
    assert (acme["label"], acme["key_status"], acme["from_env"]) == ("Acme AI", "ready", True)
    assert (acme["key_env"], acme["hint"]) == ("ACME_API_KEY", "Hosted in Pune.")
    [listed] = acme["models"]
    assert (listed["model"], listed["label"]) == (MODEL, "Acme Large")
    assert (listed["status"], listed["roles"]) == ("ready", ["query"])

    offered = next(item for item in mine["providers"] if item["provider"] == "acme")
    assert (offered["label"], offered["usable"]) == ("Acme AI", True)
    [model] = mine["models_by_provider"]["acme"]
    expected = {
        "label": "Acme Large",
        "roles": ["query"],
        "supports_structured_output": True,
        "context_window": 200000,
        "max_output_tokens": 4096,
        "input_price_per_mtok": 1.5,
        "output_price_per_mtok": 6.0,
        "reasoning_efforts": ["low", "high"],
        "default_reasoning_effort": "low",
        "selectable": True,
    }
    assert {name: model[name] for name in expected} == expected


@pytest.mark.asyncio
async def test_a_user_picks_it_and_the_role_s_call_goes_to_it_with_its_key(built: _App) -> None:
    await built.sync.run("acme")
    async with _client(built) as client:
        mine = await _get(client, "/me/settings/llm")
        model_id = mine["models_by_provider"]["acme"][0]["id"]
        path = "/api/v1/me/settings/llm/roles"
        refused = await client.put(f"{path}/routing", json={"model_id": model_id})
        saved = await client.put(f"{path}/query", json={"model_id": model_id})
    # Its spec says answers only.
    assert refused.status_code == 422
    assert saved.status_code == 200, saved.text
    assert saved.json()["data"]["answer"]["effective"]["provider"] == "acme"

    async with built.sessions() as session:
        picks = await UserRolePicks(cache=None).read(session, USER)
    resolved = await built.roles.resolve(config=built.config, picks=picks)
    role = resolved.roles[LLMRoleEnum.QUERY].config
    assert (role.provider, role.model, role.reasoning_effort) == ("acme", MODEL, "low")

    bound = RoleBoundLLMClient(
        resolver=RoleLLMResolver(
            resolver=built.resolver,
            catalog=built.settings.llm.LLM_MODEL_CATALOG,
            config=lambda: RuntimeConfig(
                llm_routing=built.config.llm_routing, llm_query=role, local_model="qwen3:8b"
            ),
        ),
        role=LLMRoleEnum.QUERY,
    )
    answer = await bound.generate(request=build_llm_request())

    sent = built.acme.requests[-1]
    assert answer.content == '{"ok": true}'
    assert str(sent.url) == "https://api.acme.test/v1/chat/completions"
    assert sent.headers["Authorization"] == f"Bearer {KEY}"
    body = json.loads(sent.content)
    assert (body["model"], body["thinking"]) == (MODEL, {"level": "low"})


@pytest.mark.asyncio
async def test_without_its_key_only_that_provider_is_off(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    _spec(tmp_path, monkeypatch, ACME)
    built = _App(Settings(), sessions)

    async with _client(built) as client:
        mine = await _get(client, "/me/settings/llm")

    states = {item["provider"]: item for item in mine["providers"]}
    assert states["acme"]["usable"] is False
    assert states["acme"]["unavailable_reason"] == "no_key"
    assert states["local"]["usable"] is True
    assert built.acme.requests == []


def test_a_model_added_to_a_provider_is_in_its_catalog_and_has_its_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = yaml.safe_load(SPEC_FILE.read_text())
    groq = next(entry for entry in data["providers"] if entry["id"] == "groq")
    groq["models"].append(
        {"id": "groq/new-model", "context_window": 65536, "max_output_tokens": 4096}
    )
    path = tmp_path / "providers.yaml"
    path.write_text(yaml.safe_dump(data))
    monkeypatch.setenv(SPEC_FILE_ENV, str(path))

    llm = Settings().llm
    assert llm.LLM_MODEL_CATALOG["groq"]["groq/new-model"].supports_structured_output
    assert budget_for("groq/new-model").max_output_tokens == 4096


# -- where the key comes from ------------------------------------------------------


@pytest.mark.asyncio
async def test_a_key_saved_in_settings_turns_the_provider_on_without_a_restart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    # No ACME_API_KEY anywhere: the key only ever comes from Settings.
    _spec(tmp_path, monkeypatch, ACME)
    built = _App(Settings(), sessions)
    with pytest.raises(LLMCredentialMissingError):
        await built.ask()
    assert built.acme.requests == []

    async with sessions() as session:
        saved = await built.credentials(session).set(
            provider="acme",
            envelope=seal_for_transport(
                built.transport, provider="acme", api_key=KEY, iat=time.time()
            ),
            actor_user_id=USER,
            request_id=None,
        )
    assert saved.key is not None and saved.key.fingerprint == KEY[-4:]

    # The same objects, not rebuilt.
    await built.sync.run("acme")
    assert await built.ask() == '{"ok": true}'
    assert {r.headers["Authorization"] for r in built.acme.requests} == {f"Bearer {KEY}"}
    async with _client(built) as client:
        mine = await _get(client, "/me/settings/llm")
        admin = await _get(client, "/settings/llm/providers")
    assert next(p for p in mine["providers"] if p["provider"] == "acme")["usable"] is True
    listed = next(p for p in admin if p["provider"] == "acme")
    assert (listed["key_status"], listed["from_env"]) == ("ready", False)

    async with sessions() as session:
        await built.credentials(session).delete(
            provider="acme", actor_user_id=USER, request_id=None
        )
    with pytest.raises(LLMCredentialMissingError):
        await built.ask()


@pytest.mark.asyncio
async def test_a_key_only_in_the_environment_works(built: _App) -> None:
    assert await built.ask() == '{"ok": true}'
    assert built.acme.requests[-1].headers["Authorization"] == f"Bearer {KEY}"


@pytest.mark.asyncio
async def test_its_key_check_asks_the_validate_url(
    built: _App, sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with sessions() as session:
        result = await built.credentials(session).test(provider="acme", user_id=USER)

    assert (result.ok, result.error_code) == (True, None)
    [sent] = built.acme.requests
    assert (sent.method, str(sent.url)) == ("GET", "https://api.acme.test/whoami")
    assert sent.headers["Authorization"] == f"Bearer {KEY}"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "code"),
    [(401, "auth_failed"), (403, "auth_failed"), (503, "provider_error")],
)
async def test_a_refused_key_is_told_apart_from_a_check_that_could_not_be_made(
    status: int,
    code: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    _spec(tmp_path, monkeypatch, ACME)
    monkeypatch.setenv("ACME_API_KEY", KEY)
    built = _App(Settings(), sessions, lambda request: httpx.Response(status))
    async with sessions() as session:
        result = await built.credentials(session).test(provider="acme", user_id=USER)
    assert (result.ok, result.error_code) == (False, code)


@pytest.mark.asyncio
async def test_its_extra_headers_are_on_every_request(
    built: _App, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await built.sync.run("acme")
    await built.ask()
    async with sessions() as session:
        await built.credentials(session).test(provider="acme", user_id=USER)

    paths = {request.url.path for request in built.acme.requests}
    assert paths == {"/v1/models", "/v1/chat/completions", "/whoami"}
    assert {r.headers["X-Acme-Team"] for r in built.acme.requests} == {"legal"}


# -- a second provider we host ourselves ----------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("counts", [False, True])
async def test_the_spec_s_flag_decides_whether_a_self_hosted_provider_uses_the_quota(
    counts: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    hosted_here = {**ACME, "needs_key": False, "counts_toward_quota": counts}
    del hosted_here["api_key_env"], hosted_here["validate_url"]
    _spec(tmp_path, monkeypatch, hosted_here)
    get_settings.cache_clear()
    try:
        built = _App(Settings(), sessions)
        with usage_scope() as used:
            await built.ask()
        assert (used.total_tokens, used.quota_tokens) == (5, 5 if counts else 0)
        assert counts_toward_quota(provider="acme", user_id=USER) is counts
        # The same rule in SQL, for the usage page.
        assert ("acme" in quota_exempt_providers()) is not counts
        assert "authorization" not in built.acme.requests[-1].headers
    finally:
        get_settings.cache_clear()


# -- a provider with an API of its own ----------------------------------------------

# The one adapter file a person adds. Nothing about its API is OpenAI's.
ADAPTER = """
from adapters.clients.llm.base import listed_model
from adapters.clients.llm.http_client import BaseLLMClient
from adapters.clients.llm.registry import register_adapter
from core.dto.clients.llm import LLMResponseDTO, LLMStreamChunkDTO, LLMTokenUsageDTO


@register_adapter("acme_native")
class AcmeNativeClient(BaseLLMClient):
    completions_path = "/answer"
    models_path = "/catalogue"

    def _headers(self, api_key):
        return {"X-Acme-Key": api_key.get_secret_value()}

    def _body(self, request, *, stream):
        return {"engine": request.inference.model or self._model, "live": stream,
                "ask": [m.content for m in request.messages]}

    def _parse(self, payload, *, requested_model):
        used = payload["spent"]
        return LLMResponseDTO(
            content=payload["reply"], provider=self.provider, model=requested_model,
            finish_reason="stop", metadata={},
            usage=LLMTokenUsageDTO(prompt_tokens=used, completion_tokens=0, total_tokens=used),
        )

    async def _parse_stream(self, events):
        async for event in events:
            yield LLMStreamChunkDTO(content=event["bit"], is_final=event["end"])

    def _listed(self, payload):
        return [listed_model(name, None) for name in payload["engines"]], None
"""


@pytest.fixture
def adapter_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """ADAPTER as a file in the adapters' package, which is all that finds it."""

    folder = tmp_path / "adapters"
    folder.mkdir()
    (folder / "acme_native.py").write_text(ADAPTER)
    monkeypatch.setattr(adapter_package, "__path__", [*adapter_package.__path__, str(folder)])
    monkeypatch.setattr(registry, "_adapters", dict(registry.adapters()))
    registry._load_modules.cache_clear()
    importlib.invalidate_caches()
    yield
    registry._load_modules.cache_clear()
    sys.modules.pop("adapters.clients.llm.acme_native", None)
    vars(adapter_package).pop("acme_native", None)


@pytest.mark.asyncio
async def test_one_adapter_file_and_one_spec_entry_add_a_provider_with_its_own_api(
    adapter_file: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    _spec(tmp_path, monkeypatch, {**ACME, "adapter": "acme_native"})
    monkeypatch.setenv("ACME_API_KEY", KEY)
    requests: list[httpx.Request] = []

    def api(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/v1/catalogue":
            return httpx.Response(200, json={"engines": [MODEL]})
        return httpx.Response(200, json={"reply": '{"ok": true}', "spent": 5})

    built = _App(Settings(), sessions, api)
    # Listed and checked (a structured call) by the app's own model sync.
    await built.sync.run("acme")
    async with _client(built) as client:
        mine = await _get(client, "/me/settings/llm")
        [model] = mine["models_by_provider"]["acme"]
        picked = await client.put(
            "/api/v1/me/settings/llm/roles/query", json={"model_id": model["id"]}
        )
    assert (model["label"], model["selectable"]) == ("Acme Large", True)
    assert picked.json()["data"]["answer"]["effective"]["provider"] == "acme"

    assert await built.ask() == '{"ok": true}'
    assert str(requests[-1].url) == "https://api.acme.test/v1/answer"
    assert requests[-1].headers["X-Acme-Key"] == KEY
    assert requests[-1].headers["X-Acme-Team"] == "legal"
    assert "authorization" not in requests[-1].headers
    assert json.loads(requests[-1].content)["engine"] == MODEL
