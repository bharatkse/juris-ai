"""
No value an exception was raised about reaches a log line or a span.
"""

from __future__ import annotations

import json
import logging
import sys
import traceback
from collections.abc import Callable

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import BaseModel, ConfigDict
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from adapters.observability import tracing
from adapters.observability.error_text import error_text, exception_traceback
from adapters.observability.logger import _build_formatter
from adapters.observability.telemetry import SafeExceptionExporter
from core.exceptions.base import AppError
from core.exceptions.client import ClientProviderError, ClientRateLimitError, ProviderErrorDetail

SECRET = "someone@example.com"


def _sql() -> None:
    engine = create_engine("sqlite://")
    with engine.connect() as connection:
        connection.execute(text("CREATE TABLE t (email TEXT CHECK (length(email) < 3))"))
        connection.execute(text("INSERT INTO t VALUES (:email)"), {"email": SECRET})


def _sql_driver_text() -> None:
    """Postgres puts the row's values in the message itself."""

    class UniqueViolationError(Exception):
        sqlstate = "23505"
        constraint_name = "uq_users_email"

    UniqueViolationError.__module__ = "asyncpg.exceptions"
    detail = f'duplicate key value violates "uq_users_email"\nDETAIL: Key (email)=({SECRET})'
    driver = UniqueViolationError(detail)
    raise IntegrityError("INSERT INTO users VALUES ($1)", None, driver) from driver


def _sql_conversion() -> None:
    try:
        raise ValueError(f"badly formed value: {SECRET}")
    except ValueError as exc:
        raise IntegrityError("SELECT $1", None, Exception(SECRET)) from exc


def _wrapped() -> None:
    try:
        _sql_driver_text()
    except IntegrityError as exc:
        raise RuntimeError("Could not save the user.") from exc


def _group() -> None:
    try:
        _sql_driver_text()
    except IntegrityError as exc:
        raise ExceptionGroup("several", [exc]) from None


def _validation() -> None:
    class Model(BaseModel):
        count: int

    Model.model_validate({"count": SECRET})


def _http() -> None:
    request = httpx.Request("GET", f"http://searxng:8080/search?q={SECRET}")
    httpx.Response(500, request=request).raise_for_status()


def _plain() -> None:
    raise RuntimeError(f"No case for {SECRET}")


def _provider() -> None:
    raise ClientProviderError(message=f"The provider said: {SECRET}")


def _http_connection() -> None:
    raise httpx.ConnectError(f"All attempts for {SECRET} failed")


def _chained() -> None:
    try:
        try:
            _http()
        except httpx.HTTPStatusError as exc:
            raise ValueError(f"bad answer for {SECRET}") from exc
    except ValueError:
        # The implicit chain ("During handling of ...") too.
        raise RuntimeError(f"giving up on {SECRET}")  # noqa: B904


def _validation_key() -> None:
    """The rejected input's own keys are in the error's location."""

    class Model(BaseModel):
        model_config = ConfigDict(extra="forbid")
        counts: dict[str, int]

    Model.model_validate({"counts": {SECRET: "x"}, SECRET: 1})


RAISERS = [
    _sql,
    _sql_driver_text,
    _sql_conversion,
    _wrapped,
    _group,
    _validation,
    _validation_key,
    _http,
    _http_connection,
    _plain,
    _provider,
    _chained,
]


def _raised(raiser: Callable[[], None]) -> Exception:
    try:
        raiser()
    except Exception as exc:
        return exc
    raise AssertionError("nothing raised")


@pytest.mark.parametrize("fmt", ["json", "text"])
@pytest.mark.parametrize("raiser", RAISERS)
def test_log_lines_carry_no_values(raiser: Callable[[], None], fmt: str) -> None:
    exc = _raised(raiser)
    assert SECRET in "".join(traceback.format_exception(exc))

    logger = logging.getLogger("test.error_text")
    record = logger.makeRecord(
        logger.name,
        logging.ERROR,
        __file__,
        1,
        "Failed: %s",
        (exc,),
        (type(exc), exc, exc.__traceback__),
        extra={"cause": exc},
    )
    # As if a handler with the standard formatter had run first.
    logging.Formatter().format(record)

    line = _build_formatter(fmt).format(record)

    assert SECRET not in line
    assert type(exc).__name__ in line
    # The traceback itself stays: that is what finds the bug.
    assert raiser.__name__ in line


def test_a_database_error_still_says_what_failed() -> None:
    assert (
        error_text(_raised(_sql_driver_text))
        == "IntegrityError: sqlstate=23505, constraint_name=uq_users_email"
    )


def test_the_chain_stays_with_each_type() -> None:
    written = exception_traceback(_raised(_chained))

    assert "HTTPStatusError: HTTP 500 from searxng" in written
    assert "direct cause" in written
    assert "During handling" in written
    assert "\nValueError\n" in written
    assert written.endswith("\nRuntimeError")


class _Fixed(ValueError):
    log_safe = True


class _FixedChild(_Fixed):
    """Not marked itself."""


@pytest.mark.parametrize(
    ("exc", "text_"),
    [
        (ValueError("bad value"), "ValueError"),
        (
            FileNotFoundError(2, "No such file", "/home/someone/will.pdf"),
            "FileNotFoundError: errno=2",
        ),
        (AppError("Case 7", error_code="CASE"), "AppError: error_code=CASE"),
        (
            ClientRateLimitError(),
            "ClientRateLimitError: The external service rate limit has been exceeded.",
        ),
        (
            ClientProviderError(message="body").with_detail(
                ProviderErrorDetail("acme", "m", "BadRequest", 400, "req-1")
            ),
            "ClientProviderError: acme call failed: HTTP 400 (BadRequest, request id req-1)",
        ),
        (_Fixed("one of ours"), "_Fixed: one of ours"),
        (_FixedChild("anything"), "_FixedChild"),
    ],
)
def test_only_a_type_marked_as_safe_keeps_its_message(exc: Exception, text_: str) -> None:
    assert error_text(exc) == text_


def test_spans_carry_no_values(monkeypatch: pytest.MonkeyPatch) -> None:
    """Our own spans, and the one the FastAPI instrumentation records by itself."""

    exported = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(SafeExceptionExporter(exported)))
    monkeypatch.setattr(
        tracing, "get_application_tracer", lambda: provider.get_tracer("application")
    )

    app = FastAPI()

    @app.get("/fail")
    async def fail() -> None:
        with tracing.span("save"):
            _sql_driver_text()

    FastAPIInstrumentor.instrument_app(app, tracer_provider=provider)
    try:
        assert TestClient(app, raise_server_exceptions=False).get("/fail").status_code == 500
    finally:
        FastAPIInstrumentor.uninstrument_app(app)

    spans = {span.name: span for span in exported.get_finished_spans()}
    events = [event for span in spans.values() for event in span.events]
    assert SECRET not in "".join(span.to_json() for span in spans.values())
    # Both recorded the exception, so the check above looked at something.
    assert {event.name for event in events} == {"exception"}
    assert len(events) >= 2
    save = spans["save"]
    assert save.status.description == (
        "IntegrityError: sqlstate=23505, constraint_name=uq_users_email"
    )
    assert "_sql_driver_text" in str(save.events[0].attributes["exception.stacktrace"])
    assert json.loads(spans["GET /fail"].to_json())["name"] == "GET /fail"


def test_uvicorn_errors_use_the_same_formatter(tmp_path, monkeypatch) -> None:
    from adapters.observability.logger import setup_logging

    root = logging.getLogger()
    before = (root.handlers[:], root.level)
    uvicorn_error = logging.getLogger("uvicorn.error")
    uvicorn_error.addHandler(logging.StreamHandler(sys.stderr))
    try:
        log_file = tmp_path / "app.log"
        setup_logging(log_file=str(log_file))
        exc = _raised(_sql_driver_text)
        uvicorn_error.error("Exception in ASGI application", exc_info=exc)

        assert uvicorn_error.handlers == []
        written = log_file.read_text()
        assert "Exception in ASGI application" in written
        assert SECRET not in written
    finally:
        root.handlers[:], _ = before[0], root.setLevel(before[1])
