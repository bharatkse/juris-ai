"""
A failed statement on the real database leaves no value in the logs or in a
span: Postgres itself puts the row's values into its error text.
"""

from __future__ import annotations

import logging
from uuid import uuid4

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from adapters.observability import tracing
from adapters.observability.logger import _build_formatter
from adapters.observability.telemetry import SafeExceptionExporter
from adapters.persistence.sqlalchemy.session import engine, session_factory

pytestmark = pytest.mark.asyncio

FAILING = {
    # The value comes back in Postgres's DETAIL line.
    "not_null": "INSERT INTO users (id, email) VALUES (:value, :value)",
    # The value comes back in the message.
    "cast": "SELECT CAST(CAST(:value AS text) AS integer)",
    # The driver refuses the value before sending it.
    "argument": "SELECT 1 WHERE 1 = CAST(:value AS integer)",
}


@pytest.mark.parametrize("statement", FAILING.values(), ids=FAILING.keys())
async def test_no_sql_value_is_logged_or_traced(
    monkeypatch: pytest.MonkeyPatch, statement: str
) -> None:
    value = f"secret-{uuid4().hex}"
    exported = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(SafeExceptionExporter(exported)))
    monkeypatch.setattr(tracing, "get_application_tracer", lambda: provider.get_tracer("test"))

    # Rolled back: nothing is stored.
    async with session_factory() as session:
        with pytest.raises(SQLAlchemyError) as caught, tracing.span("statement"):
            await session.execute(text(statement), {"value": value})
        await session.rollback()
    # Its pooled connection belongs to this test's event loop.
    await engine.dispose()

    exc = caught.value
    assert value in str(exc), "Postgres stopped returning the value: this test checks nothing"
    assert "[parameters:" not in str(exc), "hide_parameters is off"

    logger = logging.getLogger("test")
    record = logger.makeRecord(
        "test", logging.ERROR, __file__, 1, "Failed: %s", (exc,), (type(exc), exc, None)
    )
    for fmt in ("json", "text"):
        assert value not in _build_formatter(fmt).format(record)
    (span,) = exported.get_finished_spans()
    assert value not in span.to_json()
    assert span.events[0].name == "exception"
