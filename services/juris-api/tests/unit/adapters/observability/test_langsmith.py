"""
LangSmith: one switch, off by default, and nothing that was said or
raised leaves the process when it is on.
"""

from __future__ import annotations

import asyncio
import gzip
import os
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TypedDict

import langsmith
import pytest
from langgraph.graph import END, START, StateGraph
from langsmith import traceable
from langsmith.run_trees import get_cached_client
from langsmith.utils import get_env_var, tracing_is_enabled
from pydantic import SecretStr

from adapters.observability.langsmith import HIDDEN_ERROR, configure_langsmith
from config import AppSettings, LLMSettings, SecuritySettings, Settings
from core.enums import EnvironmentEnum

ENV_VARS = [
    f"{prefix}_{name}"
    for prefix in ("LANGSMITH", "LANGCHAIN")
    for name in (
        "TRACING",
        "TRACING_V2",
        "ENDPOINT",
        "PROJECT",
        "API_KEY",
        "HIDE_INPUTS",
        "HIDE_OUTPUTS",
        "HIDE_METADATA",
    )
]


@pytest.fixture(autouse=True)
def clean_langsmith(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """No LangSmith environment or global SDK state before or after a test."""

    for var in ENV_VARS:
        # setenv first, so that what the code sets itself is undone too.
        monkeypatch.setenv(var, "")
        monkeypatch.delenv(var)
    get_env_var.cache_clear()
    yield
    langsmith.configure(enabled=None, client=None, project_name=None)
    get_env_var.cache_clear()


def _settings(
    *,
    tracing: bool | None = None,
    endpoint: str = "https://api.smith.langchain.com",
    api_key: str | None = None,
) -> Settings:
    options = {} if tracing is None else {"LANGSMITH_TRACING": tracing}
    return Settings(
        app=AppSettings(ENVIRONMENT=EnvironmentEnum.TESTING),
        security=SecuritySettings(JWT_SECRET_KEY=SecretStr("test-secret")),
        llm=LLMSettings(
            SEARXNG_BASE_URL="http://localhost:8080",
            LANGSMITH_ENDPOINT=endpoint,
            LANGSMITH_PROJECT="juris-ai-test",
            LANGSMITH_API_KEY=SecretStr(api_key) if api_key else None,
            **options,
        ),
    )


def test_tracing_is_off_by_default() -> None:
    configure_langsmith(settings=_settings(api_key="a-key"))

    assert not tracing_is_enabled()


@pytest.mark.parametrize(
    "name",
    ["LANGSMITH_TRACING_V2", "LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING"],
)
def test_no_other_variable_turns_tracing_on(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """LANGSMITH_TRACING_V2=true next to LANGSMITH_TRACING=false used to trace every turn."""

    monkeypatch.setenv(name, "true")
    get_env_var.cache_clear()
    assert tracing_is_enabled()

    configure_langsmith(settings=_settings(tracing=False, api_key="a-key"))

    assert not tracing_is_enabled()
    assert os.environ[name] == "false"


def test_tracing_without_a_key_stays_off(caplog: pytest.LogCaptureFixture) -> None:
    configure_langsmith(settings=_settings(tracing=True))

    assert not tracing_is_enabled()
    assert "LANGSMITH_API_KEY is not set" in caplog.text


class _State(TypedDict):
    text: str


@pytest.fixture
def langsmith_server() -> Iterator[tuple[str, list[bytes]]]:
    """A local LangSmith that keeps every body it is sent."""

    bodies: list[bytes] = []

    class Handler(BaseHTTPRequestHandler):
        def _reply(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            bodies.append(body)
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        do_GET = do_POST = do_PATCH = _reply  # noqa: N815

        def log_message(self, *_: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}", bodies
    server.shutdown()
    thread.join()
    server.server_close()


async def _run_graph_and_planner() -> None:
    """What a turn traces: a graph run and a @traceable call, one of them failing."""

    async def answer(state: _State) -> _State:
        return {"text": f"ANSWER-SECRET to {state['text']}"}

    async def fail(state: _State) -> _State:
        raise RuntimeError("ERROR-SECRET")

    @traceable(name="planner", metadata={"who": "METADATA-SECRET"})
    async def plan(question: str) -> str:
        raise ValueError(f"ERROR-SECRET {question}")

    for node in (answer, fail):
        graph = StateGraph(_State)
        graph.add_node("step", node)
        graph.add_edge(START, "step")
        graph.add_edge("step", END)
        config = {"metadata": {"who": "METADATA-SECRET"}}
        try:
            await graph.compile().ainvoke({"text": "QUESTION-SECRET"}, config=config)
        except RuntimeError:
            pass
    with pytest.raises(ValueError):
        await plan("QUESTION-SECRET")


def test_only_names_and_timing_are_sent_when_on(
    langsmith_server: tuple[str, list[bytes]],
) -> None:
    endpoint, bodies = langsmith_server
    configure_langsmith(settings=_settings(tracing=True, endpoint=endpoint, api_key="a-key"))

    asyncio.run(_run_graph_and_planner())
    client = get_cached_client()
    client.flush()
    client.close()

    sent = b"\n".join(bodies)
    # The capture works: the runs arrived, the failed ones as failed.
    assert b'"planner"' in sent
    assert b'"step"' in sent
    assert HIDDEN_ERROR.encode() in sent
    assert b"SECRET" not in sent


def test_nothing_is_sent_when_off(langsmith_server: tuple[str, list[bytes]]) -> None:
    endpoint, bodies = langsmith_server
    configure_langsmith(settings=_settings(tracing=False, endpoint=endpoint, api_key="a-key"))

    asyncio.run(_run_graph_and_planner())

    assert bodies == []
