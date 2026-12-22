from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import ProxyTracerProvider

from infra.telemetry import build_tracer_provider, setup_telemetry


def test_endpoint_vazio_nao_registra_exporter() -> None:
    provider = build_tracer_provider(service_name="classroom-api", otlp_endpoint="")

    assert provider.resource.attributes["service.name"] == "classroom-api"
    assert provider._active_span_processor._span_processors == ()


def test_endpoint_base_aponta_o_exporter_para_v1_traces() -> None:
    provider = build_tracer_provider(
        service_name="classroom-api",
        otlp_endpoint="http://localhost:4318",
    )

    processors = provider._active_span_processor._span_processors
    assert len(processors) == 1
    processor = processors[0]
    assert isinstance(processor, BatchSpanProcessor)
    assert processor.span_exporter._endpoint == "http://localhost:4318/v1/traces"


def test_setup_instala_o_provider_quando_o_global_ainda_e_proxy(monkeypatch) -> None:
    installed: list[object] = []
    monkeypatch.setattr(
        "infra.telemetry.trace.get_tracer_provider",
        lambda: ProxyTracerProvider(),
    )
    monkeypatch.setattr(
        "infra.telemetry.trace.set_tracer_provider",
        installed.append,
    )

    provider = setup_telemetry(service_name="classroom-api", otlp_endpoint="")

    assert provider is not None
    assert installed == [provider]


def test_setup_nao_substitui_provider_ja_configurado(monkeypatch) -> None:
    existing = build_tracer_provider(service_name="classroom-api", otlp_endpoint="")
    monkeypatch.setattr("infra.telemetry.trace.get_tracer_provider", lambda: existing)

    def fail_if_called(_provider: object) -> None:
        raise AssertionError("set_tracer_provider não deveria ser chamado")

    monkeypatch.setattr("infra.telemetry.trace.set_tracer_provider", fail_if_called)

    assert (
        setup_telemetry(service_name="classroom-api", otlp_endpoint="http://localhost:4318") is None
    )
