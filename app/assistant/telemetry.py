"""Traces da aplicação: um span por etapa, conteúdo decidido pelo ambiente, exportação só para o Collector."""

import re

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from . import config

# O que vai ao trace além de identificadores e contagens é decidido por uma configuração só: o ambiente.
#   production:   nenhum conteúdo (pergunta, mensagens enviadas ao modelo, resposta).
#   development:  a pergunta, as mensagens e a resposta, com os dados pessoais do colaborador mascarados.
#   qualquer outro valor falha fechado: nada de conteúdo.
CONTENT_CAPTURE = {"development": "full"}.get(config.APP_ENV, "none")


def setup() -> None:
    resource = Resource.create({"service.name": config.OTEL_SERVICE_NAME,
                                "deployment.environment.name": config.APP_ENV})
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=f"{config.OTEL_EXPORTER_OTLP_ENDPOINT}/v1/traces")
    provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=1000))
    trace.set_tracer_provider(provider)


tracer = trace.get_tracer("assistant")


def span(name: str):
    # Exceção vira status de erro no span, mas não vira evento com mensagem e pilha: ficaria fora da
    # redação por atributo. O detalhe do erro continua nos logs da aplicação.
    return tracer.start_as_current_span(name, record_exception=False)


def mask(text: str, personal: dict[str, str]) -> str:
    """Troca os valores dos dados pessoais do colaborador por rótulos, nas formas em que aparecem no texto."""
    for label, value in personal.items():
        for form in sorted({value, value.removeprefix("R$ ").strip()} - {""}, key=len, reverse=True):
            text = text.replace(form, f"[{label}]")
        digits = re.sub(r"\D", "", value)  # a forma sem pontuação só conta isolada, não dentro de outro número
        if digits:
            text = re.sub(rf"(?<!\d){re.escape(digits)}(?!\d)", f"[{label}]", text)
    return text


def capture(span, key: str, value: str, personal: dict[str, str] | None = None) -> None:
    """Atributo de conteúdo: só existe em development, sempre mascarado. Em production, não é criado."""
    if CONTENT_CAPTURE == "full":
        span.set_attribute(key, mask(value, personal or {}))
