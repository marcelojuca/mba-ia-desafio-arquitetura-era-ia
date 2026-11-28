"""Traces da aplicação, exportados por OTLP/HTTP ao OpenTelemetry Collector.

Capture policy: content (question, answer, model messages) is recorded only
when ``APP_ENV=development``. Every other environment records structure,
origin and token usage, never content. Redaction of CPF and salary happens
in the Collector in every environment.
"""

from contextlib import contextmanager
from typing import Iterator

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span, Status, StatusCode

from . import config


def setup() -> None:
    resource = Resource.create({"service.name": config.OTEL_SERVICE_NAME,
                                "deployment.environment.name": config.APP_ENV})
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=f"{config.OTEL_EXPORTER_OTLP_ENDPOINT}/v1/traces")
    provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=1000))
    trace.set_tracer_provider(provider)


def capture_content() -> bool:
    """True only in development: the single switch for content in traces."""
    return config.APP_ENV == "development"


tracer = trace.get_tracer("assistant")


@contextmanager
def stage(name: str, **attrs) -> Iterator[Span]:
    """Child span for one stage of the flow; records and re-raises exceptions."""
    with tracer.start_as_current_span(name, record_exception=False, set_status_on_exception=False) as span:
        for key, value in attrs.items():
            if value is not None:
                span.set_attribute(key, value)
        try:
            yield span
        except Exception as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
            raise
