"""
What every provider in the spec, and every registered adapter, must do. A
provider added to llm_providers.yaml is tested here with no change; a new
adapter adds its wire format to WIRES (test_every_adapter_has_a_wire_format
fails until it does).

Requests are answered below any SDK, at httpx's transport.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import BaseModel, SecretStr

from adapters.clients.llm.base import OUTPUT_CAP_FINISH_REASONS, LLMClient
from adapters.clients.llm.http_timeouts import LLMHTTPTimeouts
from adapters.clients.llm.registry import AdapterContext, adapters, build_client
from agentic.evaluation.cut_off import CutOffSignal, find_cut_off
from application.services.llm_credentials import check_error
from config.llm_providers import ModelSpec, ProviderEntry, llm_spec
from core.completion import completion_scope
from core.credentials import CredentialStore, KeySourceEnum, ResolvedApiKey
from core.deadline import deadline_within
from core.dto.clients.llm import LLMRequestDTO
from core.exceptions.client import (
    ClientAuthenticationError,
    ClientAuthorizationError,
    ClientConnectionError,
    ClientError,
    ClientInvalidResponseError,
    ClientOutputTruncatedError,
    ClientProviderError,
    ClientRateLimitError,
    ClientRedirectError,
    ClientRequestTooLargeError,
    ClientServiceUnavailableError,
    ClientTimeoutError,
)
from core.exceptions.credentials import LLMCredentialMissingError
from core.llm_models import ModelCheckErrorEnum
from core.runtime_config import RuntimeConfig
from tests.builders.adapters.clients.llm import build_llm_message, build_llm_request
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore
from wiring.factories.executor import build_retry_classifier

KEY = "sk-contract-key-9999"
PROMPT = "Clause 7: the tenant shall pay Rs 4,20,000 by 1 March"


class Verdict(BaseModel):
    verdict_kind: str


# --- Each adapter's wire format ---------------------------------------------------


def _sse(*events: dict[str, Any]) -> httpx.Response:
    text = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
    return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})


class Wire:
    """How an API answers; HOSTED_ERRORS is what a hosted one's failures become."""

    errors: dict[int, type[ClientError]] = {
        400: ClientProviderError,
        401: ClientAuthenticationError,
        403: ClientAuthorizationError,
        404: ClientProviderError,
        413: ClientRequestTooLargeError,
        429: ClientRateLimitError,
        500: ClientServiceUnavailableError,
        503: ClientServiceUnavailableError,
    }

    def answer(self, text: str, *, cut_off: bool = False) -> httpx.Response:
        raise NotImplementedError

    def stream(self, *parts: str) -> httpx.Response:
        raise NotImplementedError

    def models(self, *names: str) -> httpx.Response:
        raise NotImplementedError


class OpenAIWire(Wire):
    usage = {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}

    def answer(self, text: str, *, cut_off: bool = False) -> httpx.Response:
        choice = {
            "message": {"role": "assistant", "content": text},
            "finish_reason": "length" if cut_off else "stop",
        }
        return httpx.Response(200, json={"id": "r", "choices": [choice], "usage": self.usage})

    def stream(self, *parts: str) -> httpx.Response:
        chunks = [{"choices": [{"delta": {"content": p}, "finish_reason": None}]} for p in parts]
        end = {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": self.usage}
        return _sse(*chunks, end)

    def models(self, *names: str) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": name, "created": 1} for name in names]})


class AnthropicWire(Wire):
    usage = {"input_tokens": 5, "output_tokens": 2}

    def answer(self, text: str, *, cut_off: bool = False) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "r",
                "content": [{"type": "text", "text": text}],
                "stop_reason": "max_tokens" if cut_off else "end_turn",
                "usage": self.usage,
            },
        )

    def stream(self, *parts: str) -> httpx.Response:
        return _sse(
            {"type": "message_start", "message": {"usage": {"input_tokens": 5}}},
            *(
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": part}}
                for part in parts
            ),
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn"},
                "usage": {"output_tokens": 2},
            },
            {"type": "message_stop"},
        )

    def models(self, *names: str) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": name} for name in names]})


class OllamaWire(Wire):
    # Its SDK's errors: any status is a provider error.
    errors = {400: ClientProviderError, 404: ClientProviderError, 500: ClientProviderError}

    @staticmethod
    def _chunk(text: str, *, done: bool, reason: str = "stop") -> dict[str, Any]:
        chunk: dict[str, Any] = {
            "model": "m",
            "message": {"role": "assistant", "content": text},
            "done": done,
        }
        if done:
            chunk |= {"done_reason": reason, "prompt_eval_count": 5, "eval_count": 2}
        return chunk

    def answer(self, text: str, *, cut_off: bool = False) -> httpx.Response:
        reason = "length" if cut_off else "stop"
        return httpx.Response(200, json=self._chunk(text, done=True, reason=reason))

    def stream(self, *parts: str) -> httpx.Response:
        chunks = [self._chunk(part, done=False) for part in parts] + [self._chunk("", done=True)]
        return httpx.Response(200, text="".join(json.dumps(chunk) + "\n" for chunk in chunks))

    def models(self, *names: str) -> httpx.Response:
        return httpx.Response(200, json={"models": [{"name": name} for name in names]})


WIRES: dict[str, Wire] = {
    "openai_compatible": OpenAIWire(),
    "anthropic": AnthropicWire(),
    "ollama": OllamaWire(),
}


# --- The provider under test ------------------------------------------------------


@dataclass
class Provider:
    entry: ProviderEntry
    answers: list[httpx.Response | Exception | Callable[[httpx.Request], Any]] = field(
        default_factory=list
    )
    requests: list[httpx.Request] = field(default_factory=list)

    @property
    def wire(self) -> Wire:
        return WIRES[self.entry.adapter]

    @property
    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(request.content) for request in self.requests]

    def client(
        self,
        *,
        store: CredentialStore | None = None,
        base_url: str | None = None,
        model: str | None = None,
    ) -> LLMClient:
        url = base_url or self.entry.base_url
        name = model or self.entry.default_model
        config = RuntimeConfig(local_base_url=url, local_model=name, local_timeout_s=30.0)
        return build_client(
            AdapterContext(
                provider=self.entry.id,
                spec=self.entry.provider(),
                model=name,
                base_url=url,
                credentials=store or StaticCredentialStore({self.entry.id: KEY}),
                timeouts=LLMHTTPTimeouts(),
                options=self.entry.options,
                runtime=lambda: config,
            )
        )

    async def respond(self, _transport: Any, request: httpx.Request) -> httpx.Response:
        await request.aread()
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if callable(answer):
            answer = await answer(request)
        answer.request = request
        return answer


ENTRIES = {entry.id: entry for entry in llm_spec().providers}
KEYED = [name for name, entry in ENTRIES.items() if entry.needs_key]


@pytest.fixture(params=list(ENTRIES))
def provider(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Provider:
    return _mocked(ENTRIES[request.param], monkeypatch)


@pytest.fixture(params=KEYED)
def hosted(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Provider:
    return _mocked(ENTRIES[request.param], monkeypatch)


def _mocked(entry: ProviderEntry, monkeypatch: pytest.MonkeyPatch) -> Provider:
    mocked = Provider(entry)
    monkeypatch.setattr(
        httpx.AsyncHTTPTransport,
        "handle_async_request",
        lambda transport, request: mocked.respond(transport, request),
    )
    return mocked


@pytest.fixture(autouse=True)
def sleep(monkeypatch: pytest.MonkeyPatch) -> Iterator[AsyncMock]:
    slept = AsyncMock()
    monkeypatch.setattr("adapters.clients.llm.http_client.asyncio.sleep", slept)
    yield slept


def _request(**changes: Any) -> LLMRequestDTO:
    request = build_llm_request(messages=(build_llm_message(content=PROMPT),), max_tokens=512)
    return replace(request, inference=replace(request.inference, **changes))


def test_every_adapter_has_a_wire_format() -> None:
    assert set(WIRES) == set(adapters())
    assert {entry.adapter for entry in ENTRIES.values()} <= set(WIRES)


# --- Requests ---------------------------------------------------------------------


async def test_a_call_sends_the_model_the_prompt_and_the_output_cap(provider: Provider) -> None:
    provider.answers = [provider.wire.answer("hello")]

    response = await provider.client().generate(request=_request())

    (request,), (body,) = provider.requests, provider.bodies
    assert str(request.url).startswith(provider.entry.base_url)
    assert body["model"] == provider.entry.default_model
    assert PROMPT in json.dumps(body["messages"], ensure_ascii=False)
    assert 512 in [*body.values(), *body.get("options", {}).values()]
    assert (response.content, response.provider) == ("hello", provider.entry.id)
    assert response.usage is not None
    assert (response.usage.prompt_tokens, response.usage.total_tokens) == (5, 7)


async def test_only_a_provider_with_a_key_is_sent_one(provider: Provider) -> None:
    provider.answers = [provider.wire.answer("hello")]

    await provider.client().generate(request=_request())

    sent = provider.requests[0].headers.get("Authorization")
    assert sent == (f"Bearer {KEY}" if provider.entry.needs_key else None)


async def test_a_structured_call_sends_the_schema_and_parses_the_answer(provider: Provider) -> None:
    provider.answers = [provider.wire.answer('{"verdict_kind": "fair"}')]

    verdict = await provider.client().generate_structured(
        request=_request(), response_model=Verdict
    )

    assert verdict.verdict_kind == "fair"
    assert "verdict_kind" in provider.requests[0].content.decode()


def _at(body: dict[str, Any], path: str) -> Any:
    value: Any = body
    for part in path.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return value


@pytest.mark.parametrize(
    ("name", "model"),
    [(e.id, m) for e in ENTRIES.values() for m in e.models if m.supports_reasoning_effort],
    ids=lambda value: value.id if isinstance(value, ModelSpec) else value,
)
async def test_each_effort_a_model_takes_goes_where_the_spec_says(
    monkeypatch: pytest.MonkeyPatch, name: str, model: ModelSpec
) -> None:
    mocked = _mocked(ENTRIES[name], monkeypatch)
    efforts = [*model.reasoning_efforts, None]
    mocked.answers = [mocked.wire.answer("ok") for _ in efforts]
    client = mocked.client(model=model.id)

    for effort in efforts:
        await client.generate(request=_request(reasoning_effort=effort))

    path = ENTRIES[name].reasoning_effort_param
    assert [_at(body, path) for body in mocked.bodies] == efforts


async def test_a_stream_yields_the_text_then_one_final_chunk_with_the_usage(
    provider: Provider,
) -> None:
    provider.answers = [provider.wire.stream("Sec", "tion")]

    chunks = [chunk async for chunk in provider.client().stream(request=_request())]

    assert "".join(chunk.content for chunk in chunks) == "Section"
    assert [chunk.is_final for chunk in chunks] == [False, False, True]
    assert chunks[-1].usage is not None and chunks[-1].usage.total_tokens == 7


async def test_the_model_list_has_the_provider_s_ids(provider: Provider) -> None:
    provider.answers = [provider.wire.models("model-a", "model-b")]

    listed = await provider.client().list_models()

    assert [item.model for item in listed] == ["model-a", "model-b"]
    assert provider.requests[0].method == "GET"


# --- Failures ---------------------------------------------------------------------


async def test_each_failure_status_is_its_client_error_and_keeps_no_body(
    provider: Provider, caplog: pytest.LogCaptureFixture
) -> None:
    for status, expected in provider.wire.errors.items():
        body = {"error": {"message": f"Invalid: {PROMPT} {KEY}"}}
        provider.answers = [httpx.Response(status, json=body) for _ in range(3)]
        caplog.clear()

        with caplog.at_level(logging.DEBUG), pytest.raises(ClientError) as caught:
            await provider.client().generate(request=_request())

        error = caught.value
        assert type(error) is expected, status
        assert error.__cause__ is None and error.__suppress_context__ is True
        assert error.provider_detail is not None
        assert error.provider_detail.provider == provider.entry.id
        assert error.provider_detail.status_code == status
        for text in (str(error), error.message, *(_record(r) for r in caplog.records)):
            assert PROMPT not in text and KEY not in text


def _record(record: logging.LogRecord) -> str:
    return record.getMessage() + json.dumps(record.__dict__, default=str)


async def test_a_provider_that_cannot_be_reached_is_a_connection_error(provider: Provider) -> None:
    provider.answers = [httpx.ConnectError("refused") for _ in range(3)]

    with pytest.raises(ClientConnectionError):
        await provider.client().generate(request=_request())


async def test_an_empty_answer_is_an_invalid_response(provider: Provider) -> None:
    provider.answers = [provider.wire.answer("  ")]

    with pytest.raises(ClientInvalidResponseError):
        await provider.client().generate(request=_request())


async def test_an_answer_cut_off_at_the_cap_is_reported_as_truncated(provider: Provider) -> None:
    provider.answers = [provider.wire.answer('{"verdict_kind": "fa', cut_off=True)]

    with pytest.raises(ClientOutputTruncatedError):
        await provider.client().generate_structured(request=_request(), response_model=Verdict)

    assert len(provider.requests) == 1


@pytest.mark.parametrize("cut_off", [False, True])
async def test_what_wrote_an_answer_and_why_it_stopped_are_noted(
    provider: Provider, cut_off: bool
) -> None:
    """For structured answers too, which come back parsed. The deadline runs the call in a task."""

    provider.answers = [
        provider.wire.answer("Half of the", cut_off=cut_off),
        provider.wire.answer('{"verdict_kind": "fair"}'),
    ]
    client = provider.client()

    with deadline_within(30):
        with completion_scope() as text:
            await client.generate(request=_request())
        with completion_scope() as structured:
            await client.generate_structured(request=_request(), response_model=Verdict)

    assert text.provider == structured.provider == provider.entry.id
    assert text.model == structured.model == provider.entry.default_model
    signal = find_cut_off("Whole.", finish_reason=text.finish_reason)
    assert signal is (CutOffSignal.OUTPUT_CAP if cut_off else None)
    assert structured.finish_reason not in (None, *OUTPUT_CAP_FINISH_REASONS)


async def test_no_answer_before_the_cap_is_truncated_and_sent_once(hosted: Provider) -> None:
    """Hidden reasoning used the whole cap: not an unusable answer, which is retried."""

    for structured in (True, False):
        hosted.requests.clear()
        hosted.answers = [hosted.wire.answer("", cut_off=True)]
        client = hosted.client()

        with pytest.raises(ClientOutputTruncatedError) as caught:
            if structured:
                await client.generate_structured(request=_request(), response_model=Verdict)
            else:
                await client.generate(request=_request())

        assert len(hosted.requests) == 1
        assert not build_retry_classifier().is_retryable(error=caught.value)
        assert check_error(caught.value) is not ModelCheckErrorEnum.STRUCTURED_OUTPUT_UNSUPPORTED


async def test_a_429_waits_out_retry_after(hosted: Provider, sleep: AsyncMock) -> None:
    hosted.answers = [
        httpx.Response(429, json={}, headers={"retry-after": "2"}),
        hosted.wire.answer("hello"),
    ]

    assert (await hosted.client().generate(request=_request())).content == "hello"
    sleep.assert_awaited_once_with(2.0)


async def test_a_429_longer_than_the_turn_fails_at_once(hosted: Provider, sleep: AsyncMock) -> None:
    hosted.answers = [httpx.Response(429, json={}, headers={"retry-after": "19"})]

    with deadline_within(10.0), pytest.raises(ClientRateLimitError):
        await hosted.client().generate(request=_request())

    sleep.assert_not_awaited()


async def test_a_connect_timeout_is_retried_and_a_read_timeout_is_not(hosted: Provider) -> None:
    hosted.answers = [httpx.ConnectTimeout("connect"), hosted.wire.answer("hello")]
    assert (await hosted.client().generate(request=_request())).content == "hello"

    hosted.requests.clear()
    hosted.answers = [httpx.ReadTimeout("read")]
    with pytest.raises(ClientTimeoutError):
        await hosted.client().generate(request=_request())
    assert len(hosted.requests) == 1


async def test_the_deadline_closes_the_connection_and_logs_it(
    provider: Provider, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Over a real socket: the server sees the client hang up."""

    monkeypatch.undo()
    received, closed = asyncio.Event(), asyncio.Event()

    async def silent(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        received.set()
        try:
            while await reader.read(65536):
                pass
        except ConnectionError:
            pass
        closed.set()
        writer.close()

    server = await asyncio.start_server(silent, "127.0.0.1", 0)
    client = provider.client(base_url=f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}")
    with (
        caplog.at_level(logging.WARNING),
        deadline_within(0.3),
        pytest.raises(ClientTimeoutError),
    ):
        await client.generate(request=_request())

    assert received.is_set()
    await asyncio.wait_for(closed.wait(), timeout=2)
    await client.aclose()
    server.close()
    (record,) = (r for r in caplog.records if getattr(r, "operation", "") == "llm_call_cancelled")
    assert (record.provider, record.cause) == (provider.entry.id, "deadline")


# --- Keys -------------------------------------------------------------------------


async def test_a_missing_key_fails_that_call_before_any_request(hosted: Provider) -> None:
    client = hosted.client(store=StaticCredentialStore())

    with pytest.raises(LLMCredentialMissingError):
        await client.generate(request=_request())
    with pytest.raises(LLMCredentialMissingError):
        _ = [chunk async for chunk in client.stream(request=_request())]
    with pytest.raises(LLMCredentialMissingError):
        await client.list_models()
    with pytest.raises(LLMCredentialMissingError):
        await client.validate_key()

    assert hosted.requests == []


async def test_a_provider_without_a_key_needs_none(monkeypatch: pytest.MonkeyPatch) -> None:
    for entry in ENTRIES.values():
        if entry.needs_key:
            continue
        mocked = _mocked(entry, monkeypatch)
        mocked.answers = [mocked.wire.answer("hello")]
        store = StaticCredentialStore()
        assert (await mocked.client(store=store).generate(request=_request())).content == "hello"
        assert store.reads == 0


async def test_each_call_reads_the_key_and_the_client_keeps_none(hosted: Provider) -> None:
    store = StaticCredentialStore({hosted.entry.id: KEY})
    hosted.answers = [hosted.wire.answer("a"), hosted.wire.answer("b")]
    client = hosted.client(store=store)

    await client.generate(request=_request())
    store.keys[hosted.entry.id] = "sk-rotated-0000"
    await client.generate(request=_request())

    assert [request.headers["Authorization"] for request in hosted.requests] == [
        f"Bearer {KEY}",
        "Bearer sk-rotated-0000",
    ]
    assert KEY not in repr(vars(client)) and "sk-rotated" not in repr(vars(client))
    assert "Authorization" not in client._http.headers  # type: ignore[attr-defined]


async def test_concurrent_calls_each_send_their_own_key(hosted: Provider) -> None:
    from contextvars import ContextVar

    caller: ContextVar[str] = ContextVar("caller")

    class PerCaller(StaticCredentialStore):
        async def get_api_key(self, provider: str) -> ResolvedApiKey:
            return ResolvedApiKey(key=SecretStr(f"key-{caller.get()}"), source=KeySourceEnum.GLOBAL)

    both = asyncio.Event()

    async def held(request: httpx.Request) -> httpx.Response:
        if len(hosted.requests) == 2:
            both.set()
        await asyncio.wait_for(both.wait(), timeout=5)
        return hosted.wire.answer("ok")

    hosted.answers = [held, held]
    client = hosted.client(store=PerCaller())

    async def call(name: str) -> None:
        caller.set(name)
        await client.generate(
            request=build_llm_request(messages=(build_llm_message(content=name),))
        )

    await asyncio.gather(call("one"), call("two"))

    for request in hosted.requests:
        name = json.loads(request.content)["messages"][-1]["content"]
        assert request.headers["Authorization"] == f"Bearer key-{name}"


# --- Redirects --------------------------------------------------------------------


async def _generate(client: LLMClient) -> None:
    await client.generate(request=_request())


async def _stream(client: LLMClient) -> None:
    _ = [chunk async for chunk in client.stream(request=_request())]


async def _list(client: LLMClient) -> None:
    await client.list_models()


async def _validate(client: LLMClient) -> None:
    await client.validate_key()


CALLS = {"chat": _generate, "stream": _stream, "model list": _list, "key check": _validate}
every_call = pytest.mark.parametrize("call", CALLS)


def _answer(wire: Wire, call: str) -> httpx.Response:
    return {
        "chat": lambda: wire.answer("hello"),
        "stream": lambda: wire.stream("hello"),
    }.get(call, lambda: wire.models("model-a"))()


def _moved(location: str) -> httpx.Response:
    return httpx.Response(307, headers={"location": location})


@every_call
@pytest.mark.parametrize("absolute", [False, True])
async def test_a_redirect_on_the_same_origin_is_followed_with_the_key_and_the_body(
    hosted: Provider, call: str, absolute: bool
) -> None:
    base = httpx.URL(hosted.entry.base_url)
    # The default port written out is the same port.
    location = f"https://{base.host}:443/moved" if absolute else "/moved"
    hosted.answers = [_moved(location), _answer(hosted.wire, call)]

    await CALLS[call](hosted.client())

    first, second = hosted.requests
    assert (second.url.host, second.url.path) == (base.host, "/moved")
    assert (second.method, second.content) == (first.method, first.content)
    assert second.headers["Authorization"] == f"Bearer {KEY}"


@every_call
@pytest.mark.parametrize(
    ("change", "host"),
    [
        ({"host": "evil.example"}, "evil.example"),
        ({"scheme": "http"}, None),
        ({"port": 8443}, None),
        ({"username": "someone", "password": "else"}, None),
    ],
    ids=["host", "scheme", "port", "user name"],
)
async def test_any_other_redirect_fails_at_once_and_sends_nothing(
    hosted: Provider,
    sleep: AsyncMock,
    caplog: pytest.LogCaptureFixture,
    call: str,
    change: dict[str, Any],
    host: str | None,
) -> None:
    base = httpx.URL(hosted.entry.base_url)
    target = base.copy_with(path="/collect", query=b"token=t0ken-in-url", **change)
    hosted.answers = [_moved(str(target))]

    with caplog.at_level(logging.DEBUG), pytest.raises(ClientRedirectError) as caught:
        await CALLS[call](hosted.client())

    # One request, to the provider: no retry, and nothing to the target.
    assert [request.url.host for request in hosted.requests] == [base.host]
    sleep.assert_not_awaited()
    expected = host or base.host
    assert expected in caught.value.message
    (record,) = (r for r in caplog.records if getattr(r, "redirect_host", None))
    assert (record.redirect_host, record.status_code) == (expected, 307)  # type: ignore[attr-defined]
    for text in (caught.value.message, *(_record(r) for r in caplog.records)):
        assert "collect" not in text and "t0ken" not in text
        assert KEY not in text and PROMPT not in text


async def test_a_later_hop_off_the_origin_is_refused_too(hosted: Provider) -> None:
    hosted.answers = [_moved("/moved"), _moved("https://evil.example/x")]

    with pytest.raises(ClientRedirectError):
        await hosted.client().generate(request=_request())

    assert len(hosted.requests) == 2


async def test_a_redirect_loop_ends(hosted: Provider, sleep: AsyncMock) -> None:
    hosted.answers = [_moved("/again") for _ in range(20)]

    with pytest.raises(ClientProviderError):
        await hosted.client().generate(request=_request())

    assert len(hosted.requests) == 5
    sleep.assert_not_awaited()


# --- The spec's extra_headers and validate_url ------------------------------------


def _with(mocked: Provider, **fields: Any) -> Provider:
    mocked.entry = ProviderEntry.model_validate(mocked.entry.model_dump() | fields)
    return mocked


@every_call
async def test_the_extra_headers_are_on_every_request_beside_the_client_s_own(
    provider: Provider, call: str
) -> None:
    before = _answer(provider.wire, call)
    provider.answers = [before, _answer(provider.wire, call)]
    await CALLS[call](provider.client())
    _with(provider, extra_headers={"X-Team": "legal", "X-Region": "in"})
    await CALLS[call](provider.client())

    plain, extra = provider.requests
    assert "x-team" not in plain.headers
    assert (extra.headers["X-Team"], extra.headers["X-Region"]) == ("legal", "in")
    for name in ("Authorization", "Content-Type", "Host", "anthropic-version"):
        assert extra.headers.get_list(name) == plain.headers.get_list(name)
    assert extra.content == plain.content


async def test_the_adapter_s_own_headers_win_over_the_extra_ones(hosted: Provider) -> None:
    hosted.answers = [hosted.wire.answer("a"), hosted.wire.answer("b")]
    await hosted.client().generate(request=_request())
    own = dict(hosted.client()._headers(SecretStr(KEY)))  # type: ignore[attr-defined]
    changed = {name: "changed" for name in own if name != "Authorization"}
    await _with(hosted, extra_headers=changed).client().generate(request=_request())

    plain, extra = hosted.requests
    assert all(extra.headers.get_list(name) == plain.headers.get_list(name) for name in own)


async def test_a_key_check_lists_the_models_unless_the_spec_has_a_validate_url(
    hosted: Provider,
) -> None:
    hosted.answers = [hosted.wire.models("a"), hosted.wire.models("a"), httpx.Response(200)]
    client = hosted.client()
    await client.list_models()
    await client.validate_key()

    url = f"https://{httpx.URL(hosted.entry.base_url).host}/me?check=1"
    await _with(hosted, validate_url=url).client().validate_key()

    listed, default, own = hosted.requests
    assert (default.method, default.url) == (listed.method, listed.url)
    assert (own.method, str(own.url), own.content) == ("GET", url, b"")
    assert own.headers["Authorization"] == f"Bearer {KEY}"


async def test_the_validate_url_is_used_for_nothing_else(hosted: Provider) -> None:
    host = httpx.URL(hosted.entry.base_url).host
    client = _with(hosted, validate_url=f"https://{host}/me").client()
    calls = ("chat", "stream", "model list")
    hosted.answers = [_answer(hosted.wire, call) for call in calls]

    for call in calls:
        await CALLS[call](client)

    assert "/me" not in [request.url.path for request in hosted.requests]


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (httpx.Response(401), ModelCheckErrorEnum.AUTH_FAILED),
        (httpx.Response(403), ModelCheckErrorEnum.AUTH_FAILED),
        (httpx.Response(500), ModelCheckErrorEnum.PROVIDER_ERROR),
        (httpx.Response(503), ModelCheckErrorEnum.PROVIDER_ERROR),
        (httpx.ReadTimeout("read"), ModelCheckErrorEnum.TIMEOUT),
        (httpx.ConnectTimeout("connect"), ModelCheckErrorEnum.TIMEOUT),
        (httpx.ConnectError("refused"), ModelCheckErrorEnum.PROVIDER_ERROR),
        (_moved("https://evil.example/"), ModelCheckErrorEnum.PROVIDER_ERROR),
    ],
    ids=["401", "403", "500", "503", "read timeout", "connect timeout", "unreachable", "redirect"],
)
@pytest.mark.parametrize("own_url", [False, True], ids=["model list", "validate_url"])
async def test_only_a_401_or_403_says_the_key_is_wrong(
    hosted: Provider,
    own_url: bool,
    answer: httpx.Response | Exception,
    code: ModelCheckErrorEnum,
) -> None:
    if own_url:
        host = httpx.URL(hosted.entry.base_url).host
        _with(hosted, validate_url=f"https://{host}/me")
    hosted.answers = [answer]

    with pytest.raises(ClientError) as caught:
        await hosted.client().validate_key()

    assert check_error(caught.value) is code
