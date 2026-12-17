from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import ProxyTracerProvider

TRACER_NAME = "locus.assistant"
_TRACES_PATH = "/v1/traces"


def traces_endpoint(otlp_endpoint: str) -> str:
    """Completa a URL base do coletor com o caminho HTTP de traces."""
    base = otlp_endpoint.strip().rstrip("/")
    if base.endswith(_TRACES_PATH):
        return base
    return f"{base}{_TRACES_PATH}"


def build_tracer_provider(*, service_name: str, otlp_endpoint: str) -> TracerProvider:
    """Monta o provider. Sem endpoint, os spans existem e não saem do processo."""
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    endpoint = otlp_endpoint.strip()
    if endpoint:
        provider.add_span_processor(
            BatchSpanProcessor(
                OTLPSpanExporter(endpoint=traces_endpoint(endpoint)),
                schedule_delay_millis=1000,
            )
        )
    return provider


def setup_telemetry(*, service_name: str, otlp_endpoint: str) -> TracerProvider | None:
    """Instala o provider global uma vez. Um provider de teste já instalado permanece."""
    current = trace.get_tracer_provider()
    if not isinstance(current, ProxyTracerProvider):
        return None
    provider = build_tracer_provider(service_name=service_name, otlp_endpoint=otlp_endpoint)
    trace.set_tracer_provider(provider)
    return provider


def get_tracer() -> trace.Tracer:
    return trace.get_tracer(TRACER_NAME)
