import asyncio
import sys

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

_SPAN_EXPORTER = InMemorySpanExporter()


@pytest.fixture(scope="session", autouse=True)
def span_exporter() -> InMemorySpanExporter:
    """Guarda os spans em memória para os testes não dependerem do Jaeger."""
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(_SPAN_EXPORTER))
    trace.set_tracer_provider(provider)
    return _SPAN_EXPORTER


@pytest.fixture(autouse=True)
def _clear_finished_spans(span_exporter: InMemorySpanExporter) -> None:
    span_exporter.clear()


@pytest.fixture(scope="session")
def anyio_backend():
    """Garante que pytest-asyncio use asyncio como backend."""
    return "asyncio"
