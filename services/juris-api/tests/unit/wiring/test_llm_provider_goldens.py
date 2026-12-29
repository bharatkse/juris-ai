"""
Every catalog model behaves as it did before the providers moved into one
spec (config/llm_providers.yaml, JA-127): what goes over the wire (URL, body,
transport timeouts), what comes back, how each failure is mapped and how
often it is tried, and the timeouts, budgets and effort a role resolves to.

goldens/llm_providers.json was captured from develop (d246d319), before the
refactor, by this same file. The capture point is httpx's transport, below
any SDK. Only what the golden holds is compared, so adding a model or a
provider needs no change here; to pin a new one too, run
``UPDATE_LLM_GOLDENS=1 make test-unit TARGET=wiring/test_llm_provider_goldens.py``
(the diff must only add lines for it). One change since: a local answer has its
finish_reason (was null).
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import BaseModel, Field

from application.services.user_llm_settings import UserRoleResolver
from config import LLMSettings
from config.model_budget import merge_budget_overrides
from core.dto.clients.llm import LLMMessageDTO, LLMRequestDTO
from core.dto.inference import LLMInferenceConfig
from core.enums import MessageRoleEnum
from core.exceptions.client import ClientError
from core.llm_roles import LLMRoleConfig, LLMRoleEnum
from core.runtime_config import RuntimeConfig, runtime_config_scope
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore
from wiring.factories.executor import agent_budget_for
from wiring.factories.llm_resolver import (
    RoleBoundLLMClient,
    RoleLLMResolver,
    build_llm_resolver,
)
from wiring.factories.planner import planner_timeout_s

GOLDEN = Path(__file__).parent / "goldens" / "llm_providers.json"
STATUSES = (400, 401, 403, 404, 408, 409, 413, 422, 429, 500, 503, 529)


class Decision(BaseModel):
    """A schema with the features the real ones use."""

    kind: Literal["TOOL_CALL", "FINAL"]
    confidence: float = Field(ge=0, le=1)
    arguments: dict[str, Any] | None = None
    notes: list[str] = Field(default_factory=list, max_length=3)


ANSWER = {"kind": "FINAL", "confidence": 0.5, "arguments": None, "notes": []}
REQUEST = LLMRequestDTO(
    messages=(
        LLMMessageDTO(role=MessageRoleEnum.SYSTEM, content="You are careful."),
        LLMMessageDTO(role=MessageRoleEnum.USER, content="Hello"),
        LLMMessageDTO(role=MessageRoleEnum.ASSISTANT, content="Hi"),
        LLMMessageDTO(role=MessageRoleEnum.USER, content="Decide."),
    ),
    inference=LLMInferenceConfig(temperature=0.0, top_p=0.9, max_output_tokens=777),
    response_schema={"type": "object", "title": "Narrower"},
)


def _sse(*events: dict[str, Any] | str) -> httpx.Response:
    lines = [e if isinstance(e, str) else json.dumps(e) for e in events]
    return httpx.Response(
        200,
        content="".join(f"data: {line}\n\n" for line in lines).encode(),
        headers={"content-type": "text/event-stream"},
    )


_OPENAI_USAGE = {
    "prompt_tokens": 11,
    "completion_tokens": 7,
    "total_tokens": 18,
    "completion_tokens_details": {"reasoning_tokens": 3},
}


def _answer(request: httpx.Request) -> httpx.Response:
    """A successful answer in the wire format of whichever API was called."""

    path = request.url.path
    if request.method == "GET":
        return httpx.Response(200, json={"object": "list", "data": [], "has_more": False})
    body = json.loads(request.content)
    model, stream, text = body["model"], body.get("stream"), json.dumps(ANSWER)
    if path.endswith("/api/chat"):
        done = {
            "model": model,
            "message": {"role": "assistant", "content": text},
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 11,
            "eval_count": 7,
        }
        return httpx.Response(200, content=json.dumps(done).encode() + b"\n")
    if path.endswith("/messages"):
        usage = {
            "input_tokens": 11,
            "output_tokens": 7,
            "output_tokens_details": {"thinking_tokens": 3},
        }
        if stream:
            return _sse(
                {"type": "message_start", "message": {"usage": {"input_tokens": 11}}},
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "He"}},
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "llo"}},
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn"},
                    "usage": {"output_tokens": 7},
                },
                {"type": "message_stop"},
            )
        return httpx.Response(
            200,
            json={
                "id": "r1",
                "model": model,
                "content": [{"type": "text", "text": text}],
                "stop_reason": "end_turn",
                "usage": usage,
            },
        )
    base = {"id": "r1", "object": "chat.completion", "created": 1, "model": model}
    if stream:
        chunk = {**base, "object": "chat.completion.chunk"}

        def choice(delta: dict[str, Any], finish: str | None) -> dict[str, Any]:
            return {**chunk, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}

        last = choice({}, "stop")
        if "stream_options" not in body:
            # Groq puts the usage of a stream on its last chunk.
            last["x_groq"] = {"id": "r1", "usage": _OPENAI_USAGE}
            return _sse(choice({"content": "He"}, None), choice({"content": "llo"}, None), last)
        return _sse(
            choice({"content": "He"}, None),
            choice({"content": "llo"}, None),
            last,
            {**chunk, "choices": [], "usage": _OPENAI_USAGE},
            "[DONE]",
        )
    message = {"role": "assistant", "content": text}
    return httpx.Response(
        200,
        json={
            **base,
            "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
            "usage": _OPENAI_USAGE,
        },
    )


class Wire:
    """httpx's transport, replaced: records each request, answers with ``respond``."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.respond = _answer

    async def handle(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        headers = request.headers
        self.requests.append(
            {
                "method": request.method,
                "url": str(request.url),
                "authorization": headers.get("authorization"),
                "api_version": headers.get("anthropic-version"),
                "timeout": request.extensions["timeout"],
                "body": json.loads(request.content) if request.content else None,
            }
        )
        response = self.respond(request)
        response.request = request
        return response

    def take(self) -> list[dict[str, Any]]:
        taken, self.requests = self.requests, []
        return taken


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch) -> Iterator[Wire]:
    wire = Wire()

    async def handle(_self: Any, request: httpx.Request) -> httpx.Response:
        return await wire.handle(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    yield wire


async def _outcome(call: Any) -> dict[str, Any]:
    try:
        result = await call
    except ClientError as exc:
        detail = exc.provider_detail
        return {
            "error": type(exc).__name__,
            "status_code": detail.status_code if detail else None,
            "request_id": detail.request_id if detail else None,
        }
    return {"ok": json.loads(json.dumps(result, default=str))}


async def _collect(client: RoleBoundLLMClient) -> list[dict[str, Any]]:
    return [
        {
            "content": chunk.content,
            "is_final": chunk.is_final,
            "finish_reason": chunk.finish_reason,
            "usage": _usage(chunk.usage),
        }
        async for chunk in client.stream(request=REQUEST)
    ]


def _usage(usage: Any) -> dict[str, Any] | None:
    if usage is None:
        return None
    return {
        "prompt": usage.prompt_tokens,
        "completion": usage.completion_tokens,
        "total": usage.total_tokens,
        "reasoning": usage.reasoning_tokens,
    }


class _NoCatalog:
    async def catalog(self) -> Any:  # pragma: no cover - not reached
        raise AssertionError


async def capture(wire: Wire) -> dict[str, Any]:
    settings_llm = LLMSettings()
    providers, catalog = settings_llm.LLM_PROVIDERS, settings_llm.LLM_MODEL_CATALOG

    class _Settings:
        llm = settings_llm

    keys = StaticCredentialStore({name: f"key-{name}" for name in providers})  # type: ignore[misc]
    resolver = build_llm_resolver(settings=_Settings(), credentials=keys)  # type: ignore[arg-type]
    roles = RoleLLMResolver(resolver=resolver, catalog=catalog)
    user_roles = UserRoleResolver(
        keys=keys,
        catalog=_NoCatalog(),
        providers=providers,
        model_capabilities=catalog,
    )
    budgets = merge_budget_overrides("")
    out: dict[str, Any] = {
        "default_roles": {
            "routing": settings_llm.llm_routing_role,
            "query": settings_llm.llm_query_role,
        },
        "default_models": {name: settings_llm.default_model_for(name) for name in providers},
        "internal_models": {
            "failover": settings_llm.PLANNER_FAILOVER_PROVIDER,
            "judge": str(settings_llm.JUDGE_MODEL),
            "summarization": str(settings_llm.SUMMARIZATION_MODEL),
            "memory_extraction": str(settings_llm.MEMORY_EXTRACTION_MODEL),
        },
        "budgets": {name: budget.model_dump() for name, budget in sorted(budgets.items())},
        "providers": {},
        "models": {},
    }
    for name, info in providers.items():
        out["providers"][name] = info.model_dump(
            include={
                "label",
                "base_url",
                "needs_key",
                "models_url",
                "planner_timeout_s",
                "agent_budget_s",
                "check_timeout_s",
                "turn_deadline_s",
                "key_entry",
                "catalog_only",
            }
        )
        for model, entry in catalog[name].items():
            role = user_roles.with_default_effort(LLMRoleConfig(provider=name, model=model))
            config = RuntimeConfig(
                llm_routing=role, llm_query=role, local_base_url="http://ollama:11434"
            )
            client = RoleBoundLLMClient(resolver=roles, role=LLMRoleEnum.QUERY)
            with runtime_config_scope(config):
                seen: dict[str, Any] = {
                    "capabilities": entry.model_dump(
                        mode="json",
                        include={
                            "supports_structured_output",
                            "reasoning",
                            "supports_reasoning_effort",
                            "reasoning_efforts",
                            "default_reasoning_effort",
                            "input_price_per_mtok",
                            "output_price_per_mtok",
                            "cost_gated",
                        },
                    ),
                    "role": role.to_value(),
                    "planner_timeout_s": planner_timeout_s(config, providers),
                    "agent_budget_s": agent_budget_for(providers)().max_execution_time_seconds,
                    "sends_response_schema": client.sends_response_schema,
                }
                response = await client.generate(request=REQUEST)
                seen["generate"] = {
                    "requests": wire.take(),
                    "response": {
                        "content": response.content,
                        "provider": response.provider,
                        "model": response.model,
                        "finish_reason": response.finish_reason,
                        "usage": _usage(response.usage),
                    },
                }
                answer = await client.generate_structured(request=REQUEST, response_model=Decision)
                seen["structured"] = {
                    "requests": wire.take(),
                    "answer": answer.model_dump(),
                }
                seen["stream"] = {"chunks": await _collect(client), "requests": wire.take()}
                if model == next(iter(catalog[name])):
                    seen["failures"] = await _failures(client, wire)
            out["models"][f"{name}/{model}"] = seen
    await resolver.aclose()
    return json.loads(json.dumps(out))


async def _failures(client: RoleBoundLLMClient, wire: Wire) -> dict[str, Any]:
    failures: dict[str, Any] = {}

    async def record(label: str, respond: Any) -> None:
        wire.respond = respond
        outcome = await _outcome(client.generate(request=REQUEST))
        failures[label] = {**outcome, "attempts": len(wire.take())}
        wire.respond = _answer

    def status(code: int, body: dict[str, Any] | None = None) -> Any:
        def respond(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                code,
                json=body or {"error": {"message": "secret prompt", "type": "x"}},
                headers={"x-request-id": "req_o", "request-id": "req_a"},
            )

        return respond

    def raising(exc: type[httpx.TransportError]) -> Any:
        def respond(_request: httpx.Request) -> httpx.Response:
            raise exc("secret prompt")

        return respond

    for code in STATUSES:
        await record(str(code), status(code))
    for exc in (httpx.ConnectTimeout, httpx.ReadTimeout, httpx.ConnectError, httpx.ReadError):
        await record(exc.__name__, raising(exc))
    over_cap = {"error": {"message": "(TPM): Limit 8000, Requested 8882", "type": "tokens"}}
    await record("429 over the cap", status(429, over_cap))
    bad_json = {"error": {"message": "Failed to generate JSON.", "code": "json_validate_failed"}}
    await record("400 json_validate_failed", status(400, bad_json))
    return failures


async def test_every_model_behaves_as_before_the_provider_spec(wire: Wire) -> None:
    seen = await capture(wire)
    if os.environ.get("UPDATE_LLM_GOLDENS") == "1":
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(json.dumps(seen, indent=2, sort_keys=True) + "\n")
    golden = json.loads(GOLDEN.read_text())
    assert seen.keys() == golden.keys()
    for section, expected in golden.items():
        assert expected.keys() <= seen[section].keys(), section
        for name, entry in expected.items():
            assert seen[section][name] == entry, f"{section}: {name}"
