import importlib

from assistant import config, telemetry

PESSOAL = {"CPF": "418.273.905-61", "SALÁRIO": "R$ 4.850,00"}


class SpanFake:
    def __init__(self):
        self.attributes = {}

    def set_attribute(self, key, value):
        self.attributes[key] = value


def test_mask_troca_os_valores_pessoais_em_qualquer_forma():
    texto = "CPF: 418.273.905-61\nCPF sem pontuação: 41827390561\nSalário: R$ 4.850,00\nSó o valor: 4.850,00"
    mascarado = telemetry.mask(texto, PESSOAL)
    assert "418.273.905-61" not in mascarado and "41827390561" not in mascarado
    assert "4.850,00" not in mascarado
    assert mascarado == "CPF: [CPF]\nCPF sem pontuação: [CPF]\nSalário: [SALÁRIO]\nSó o valor: [SALÁRIO]"


def _ambiente(monkeypatch, valor):
    monkeypatch.setenv("APP_ENV", valor)
    importlib.reload(config)
    importlib.reload(telemetry)
    return telemetry


def test_captura_de_conteudo_e_decidida_pelo_ambiente(monkeypatch):
    try:
        assert _ambiente(monkeypatch, "production").CONTENT_CAPTURE == "none"
        assert _ambiente(monkeypatch, "development").CONTENT_CAPTURE == "full"
        assert _ambiente(monkeypatch, "staging").CONTENT_CAPTURE == "none"  # desconhecido falha fechado
    finally:
        monkeypatch.delenv("APP_ENV", raising=False)
        monkeypatch.setenv("APP_ENV", "production")
        _ambiente(monkeypatch, "production")
        monkeypatch.delenv("APP_ENV", raising=False)


def test_em_production_nenhum_atributo_de_conteudo_e_criado(monkeypatch):
    modulo = _ambiente(monkeypatch, "production")
    span = SpanFake()
    modulo.capture(span, "app.question", "Quantos dias de férias eu tenho?")
    assert span.attributes == {}


def test_em_development_o_conteudo_vai_mascarado(monkeypatch):
    modulo = _ambiente(monkeypatch, "development")
    span = SpanFake()
    modulo.capture(span, "gen_ai.prompt.1.content", "CPF: 418.273.905-61\nSalário: R$ 4.850,00", PESSOAL)
    modulo.capture(span, "app.question", "Quantos dias de férias eu tenho?")
    assert span.attributes["gen_ai.prompt.1.content"] == "CPF: [CPF]\nSalário: [SALÁRIO]"
    assert span.attributes["app.question"] == "Quantos dias de férias eu tenho?"
