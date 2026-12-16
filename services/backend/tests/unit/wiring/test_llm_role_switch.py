"""
An LLM role end to end, without a restart: an ``llm.query`` row written,
RuntimeSettingsService refreshed, and the next turn's call goes to the new
provider and model, which its "chat {model}" span records (GenAI attributes,
the role). Spans carry neither the prompt nor the key, on success or failure.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator

import httpx
import pytest
import pytest_asyncio
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from adapters.clients.llm.groq import GroqClient
from adapters.observability import tracing
from adapters.persistence.sqlalchemy.models.system_setting import SystemSetting, SystemSettingAudit
from config import AppSettings, LLMSettings, Settings
from config.features import FeatureSettings
from core.enums import EnvironmentEnum, LLMProviderEnum
from core.exceptions.client import ClientProviderError
from core.llm_roles import LLMRoleConfig, LLMRoleEnum
from core.runtime_config import RuntimeConfig, runtime_config_scope
from tests.builders.adapters.clients.llm import build_llm_message, build_llm_request
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore
from wiring.factories.llm_resolver import RoleBoundLLMClient, RoleLLMResolver, build_llm_resolver
from wiring.runtime_settings import RuntimeSettingsService

GROQ_KEY = "gsk_span-test-key-1234"
XAI_KEY = "xai-span-test-key-5678"
GROQ_MODEL = "openai/gpt-oss-120b"
GROQ_QUERY = RuntimeConfig(llm_query=LLMRoleConfig(provider="groq", model=GROQ_MODEL))
PROMPT = "Draft a notice to the tenant at 14 MG Road about clause 9"


def _completion(model: str) -> dict[str, object]:
    return {
        "id": "c",
        "object": "chat.completion",
        "created": 0,
        "model": model,
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14},
    }


def _answering(status: int = 200):
    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if status != 200:
            return httpx.Response(status, json={"error": {"message": f"bad: {body['messages']}"}})
        return httpx.Response(200, json=_completion(body["model"]))

    return respond


@pytest.fixture
def spans(monkeypatch: pytest.MonkeyPatch) -> Iterator[InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(tracing, "get_tracer", provider.get_tracer)
    yield exporter
    provider.shutdown()


@pytest_asyncio.fixture
async def factory(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    maker = async_sessionmaker(engine, expire_on_commit=False)
    yield maker
    async with maker() as session:
        await session.execute(delete(SystemSettingAudit))
        await session.execute(delete(SystemSetting))
        await session.commit()


async def _write_query_role(
    factory: async_sessionmaker[AsyncSession], value: dict[str, str], *, version: int
) -> None:
    async with factory() as session:
        row = await session.get(SystemSetting, "llm.query")
        if row is None:
            session.add(
                SystemSetting(key="llm.query", value=value, value_type="llm_role", version=version)
            )
        else:
            row.value = value
            row.version = version
        await session.commit()


def _settings() -> Settings:
    return Settings(
        app=AppSettings(ENVIRONMENT=EnvironmentEnum.TESTING),
        llm=LLMSettings(PLANNER_FAILOVER_PROVIDER="groq", LLM_LOCAL_BASE_URL="http://o:11434"),
        features=FeatureSettings(RAG_ENABLED=True, ROUTING_LLM_PROVIDER="default"),
    )


def _query_client(settings: Settings, transport_for) -> RoleBoundLLMClient:
    resolver = build_llm_resolver(
        settings=settings,
        credentials=StaticCredentialStore(
            {LLMProviderEnum.GROQ: GROQ_KEY, LLMProviderEnum.XAI: XAI_KEY}
        ),
    )
    real_factory = resolver._client_factory
    assert real_factory is not None

    def with_mock_transport(provider: LLMProviderEnum, model: str):
        client = real_factory(provider, model)
        _mock(client, transport_for)
        return client

    resolver._client_factory = with_mock_transport
    _mock(resolver.get(LLMProviderEnum.GROQ), transport_for)
    return RoleBoundLLMClient(
        resolver=RoleLLMResolver(resolver=resolver, catalog=settings.llm.LLM_MODEL_CATALOG),
        role=LLMRoleEnum.QUERY,
    )


def _mock(client, transport_for) -> None:
    transport = httpx.MockTransport(transport_for)
    if isinstance(client, GroqClient):
        client._client._client._transport = transport
    else:
        client._http = httpx.AsyncClient(base_url=client._http.base_url, transport=transport)


def _dump(span: ReadableSpan) -> str:
    return json.dumps(
        {
            "attributes": dict(span.attributes or {}),
            "events": [
                {"name": e.name, "attributes": dict(e.attributes or {})} for e in span.events
            ],
            "status": span.status.description,
        },
        default=str,
    )


@pytest.mark.asyncio
async def test_a_role_written_to_the_database_applies_to_the_next_turn(
    factory, spans: InMemorySpanExporter
) -> None:
    settings = _settings()
    service = RuntimeSettingsService(settings=settings, session_factory=factory, ttl_seconds=30)
    await service.start()
    try:
        client = _query_client(settings, _answering())
        # The query role defaults to the local model: start from Groq.
        await _write_query_role(factory, {"provider": "groq", "model": GROQ_MODEL}, version=1)
        service.invalidate()

        with runtime_config_scope(await service.snapshot()):
            await client.generate(request=build_llm_request())

        await _write_query_role(factory, {"provider": "xai", "model": "grok-4.7"}, version=2)
        service.invalidate()  # what the NOTIFY does

        with runtime_config_scope(await service.snapshot()):
            response = await client.generate(request=build_llm_request())
    finally:
        await service.stop()

    assert response.provider == "xai"
    before, after = (dict(s.attributes or {}) for s in spans.get_finished_spans())
    assert (before["gen_ai.system"], before["gen_ai.request.model"]) == (
        "groq",
        GROQ_MODEL,
    )
    assert (after["gen_ai.system"], after["gen_ai.request.model"]) == ("xai", "grok-4.7")
    assert after["juris.llm.role"] == "query"
    assert after["gen_ai.operation.name"] == "chat"
    assert after["gen_ai.response.model"] == "grok-4.7"
    assert (after["gen_ai.usage.input_tokens"], after["gen_ai.usage.output_tokens"]) == (11, 3)
    assert spans.get_finished_spans()[1].name == "chat grok-4.7"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [200, 400])
async def test_spans_carry_neither_the_prompt_nor_the_key(
    spans: InMemorySpanExporter, status: int
) -> None:
    client = _query_client(_settings(), _answering(status))
    request = build_llm_request(messages=(build_llm_message(content=PROMPT),))

    with runtime_config_scope(GROQ_QUERY):
        if status == 200:
            await client.generate(request=request)
        else:
            with pytest.raises(ClientProviderError):
                await client.generate(request=request)

    (span,) = spans.get_finished_spans()
    dumped = _dump(span)
    assert PROMPT not in dumped
    assert GROQ_KEY not in dumped
    if status != 200:
        assert span.status.description is not None
        assert "HTTP 400" in span.status.description
