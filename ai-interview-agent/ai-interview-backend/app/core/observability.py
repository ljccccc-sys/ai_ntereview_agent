import logging
from contextlib import contextmanager

from app.core.config import settings


logger = logging.getLogger(__name__)
_configured = False


def configure_observability(app=None, service_name: str = "ai-interview-api") -> None:
    global _configured
    if _configured or not settings.OTEL_ENABLED:
        return
    try:
        from opentelemetry import metrics, trace
        from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.celery import CeleryInstrumentor
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        from opentelemetry.instrumentation.redis import RedisInstrumentor
        from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

        resource = Resource.create({
            "service.name": service_name,
            "deployment.environment": settings.ENV,
        })
        tracer_provider = TracerProvider(
            resource=resource,
            sampler=ParentBased(TraceIdRatioBased(settings.OTEL_TRACE_SAMPLE_RATIO)),
        )
        tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(
            endpoint=settings.OTEL_EXPORTER_OTLP_ENDPOINT,
            insecure=settings.OTEL_EXPORTER_OTLP_INSECURE,
        )))
        trace.set_tracer_provider(tracer_provider)

        metric_reader = PeriodicExportingMetricReader(
            OTLPMetricExporter(
                endpoint=settings.OTEL_EXPORTER_OTLP_ENDPOINT,
                insecure=settings.OTEL_EXPORTER_OTLP_INSECURE,
            ),
            export_interval_millis=settings.OTEL_METRIC_EXPORT_INTERVAL_MS,
        )
        metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=[metric_reader]))

        if app is not None:
            FastAPIInstrumentor.instrument_app(app, excluded_urls="/api/v1/config/health")
        HTTPXClientInstrumentor().instrument()
        RedisInstrumentor().instrument()
        CeleryInstrumentor().instrument()

        from app.db.base import get_engine
        SQLAlchemyInstrumentor().instrument(engine=get_engine().sync_engine)
        _configured = True
    except ImportError:
        logger.warning("OpenTelemetry dependencies are unavailable; telemetry is disabled")
    except Exception:
        logger.exception("Failed to initialize OpenTelemetry; application will continue")


def current_trace_id() -> str | None:
    try:
        from opentelemetry import trace
        span_context = trace.get_current_span().get_span_context()
        if span_context.is_valid:
            return format(span_context.trace_id, "032x")
    except ImportError:
        return None
    return None


@contextmanager
def traced_span(name: str, **attributes):
    try:
        from opentelemetry import trace
        with trace.get_tracer("ai_interview").start_as_current_span(name, attributes=attributes) as span:
            yield span
    except ImportError:
        yield None
