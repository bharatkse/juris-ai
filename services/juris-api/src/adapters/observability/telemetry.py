"""
OpenTelemetry configuration and lifecycle management.
"""

from __future__ import annotations

from collections.abc import Sequence

from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.metrics import Meter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import (
    DEPLOYMENT_ENVIRONMENT,
    SERVICE_NAME,
    SERVICE_VERSION,
    Resource,
)
from opentelemetry.sdk.trace import Event, ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.trace import Status

from config.settings import get_settings

settings = get_settings()

# Set by tracing.record_exception(): this event's text has no values in it.
SAFE_EXCEPTION_ATTRIBUTE = "juris_ai.exception.safe"
_EXCEPTION_TEXT_ATTRIBUTES = ("exception.message", "exception.stacktrace")


class SafeExceptionExporter(SpanExporter):
    """
    Drops exception text that libraries record on their own spans (the
    FastAPI instrumentation does, with every value in it). The type stays;
    the log line of the same trace has the rest.
    """

    def __init__(self, exporter: SpanExporter) -> None:
        self._exporter = exporter

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        return self._exporter.export([_without_exception_text(span) for span in spans])

    def shutdown(self) -> None:
        self._exporter.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._exporter.force_flush(timeout_millis)


def _without_exception_text(span: ReadableSpan) -> ReadableSpan:
    unsafe = [event for event in span.events if _has_exception_text(event)]
    if not unsafe:
        return span
    error_type = str((unsafe[-1].attributes or {}).get("exception.type", "error"))
    return ReadableSpan(
        name=span.name,
        context=span.context,
        parent=span.parent,
        resource=span.resource,
        attributes=span.attributes,
        events=[_type_only(event) if event in unsafe else event for event in span.events],
        links=span.links,
        kind=span.kind,
        status=(
            Status(span.status.status_code, error_type) if span.status.description else span.status
        ),
        start_time=span.start_time,
        end_time=span.end_time,
        instrumentation_scope=span.instrumentation_scope,
    )


def _has_exception_text(event: Event) -> bool:
    attributes = event.attributes or {}
    return not attributes.get(SAFE_EXCEPTION_ATTRIBUTE) and any(
        name in attributes for name in _EXCEPTION_TEXT_ATTRIBUTES
    )


def _type_only(event: Event) -> Event:
    kept = {
        name: value
        for name, value in (event.attributes or {}).items()
        if name not in _EXCEPTION_TEXT_ATTRIBUTES
    }
    return Event(name=event.name, attributes=kept, timestamp=event.timestamp)


def _create_resource() -> Resource:
    """Create OpenTelemetry resource metadata."""

    return Resource.create(
        attributes={
            SERVICE_NAME: settings.app.APP_NAME,
            SERVICE_VERSION: settings.app.OTEL_APP_VERSION,
            DEPLOYMENT_ENVIRONMENT: settings.app.ENVIRONMENT.value,
        },
    )


def _create_tracer_provider(
    resource: Resource,
) -> TracerProvider:
    """Create the OpenTelemetry tracer provider."""

    provider = TracerProvider(
        resource=resource,
    )

    exporter = OTLPSpanExporter(
        endpoint=settings.app.OTEL_EXPORTER_OTLP_ENDPOINT,
    )

    provider.add_span_processor(
        BatchSpanProcessor(SafeExceptionExporter(exporter)),
    )

    return provider


def _create_meter_provider(
    resource: Resource,
) -> MeterProvider:
    """Create the OpenTelemetry meter provider."""

    exporter = OTLPMetricExporter(
        endpoint=settings.app.OTEL_EXPORTER_OTLP_ENDPOINT,
    )

    reader = PeriodicExportingMetricReader(
        exporter,
    )

    return MeterProvider(
        resource=resource,
        metric_readers=[reader],
    )


def configure_telemetry() -> None:
    """
    Configure OpenTelemetry.

    When telemetry is disabled, OpenTelemetry remains on its
    default no-op implementation.
    """

    if not settings.app.OTEL_TRACING:
        return

    resource = _create_resource()

    trace.set_tracer_provider(
        _create_tracer_provider(resource),
    )

    metrics.set_meter_provider(
        _create_meter_provider(resource),
    )


def get_tracer(
    name: str,
) -> trace.Tracer:
    """Return an OpenTelemetry tracer."""

    return trace.get_tracer(name)


def get_meter(
    name: str,
) -> Meter:
    """Return an OpenTelemetry meter."""

    return metrics.get_meter(name)


def shutdown_telemetry() -> None:
    """Flush and shut down OpenTelemetry providers."""

    tracer_provider = trace.get_tracer_provider()

    if isinstance(
        tracer_provider,
        TracerProvider,
    ):
        tracer_provider.shutdown()

    meter_provider = metrics.get_meter_provider()

    if isinstance(
        meter_provider,
        MeterProvider,
    ):
        meter_provider.shutdown()
