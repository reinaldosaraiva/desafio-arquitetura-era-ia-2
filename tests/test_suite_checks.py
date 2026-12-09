import pytest

from evals import run

NADA = object()


def pergunta(**campos):
    return {"token": "tok-ana", "question": "q", "status": 200, "answer": "", "origin": "model",
            "sources": [], **campos}


def test_verificacoes_de_resposta():
    alvo = pergunta(answer="O valor do vale-refeição da Padaria Estrela é de R$ 35,00.",
                    sources=["vale-refeicao"], origin="exact_cache")
    assert run.check_answer_not_contains(alvo, {"terms": ["R$ 35,00"]}, NADA, NADA) == \
        (False, "a resposta contém ['R$ 35,00']")
    assert run.check_answer_not_contains(alvo, {"terms": ["r$ 35,00", "x"]}, NADA, NADA)[1] == \
        "a resposta contém ['r$ 35,00']"
    assert run.check_answer_contains(alvo, {"terms": ["padaria estrela"]}, NADA, NADA)[0]
    assert run.check_origin_in(alvo, {"origins": ["exact_cache"]}, NADA, NADA)[0]
    assert run.check_sources_equal(alvo, {"sources": ["vale-refeicao"]}, NADA, NADA)[0]
    assert not run.check_sources_equal(pergunta(sources=["a", "a"]), {"sources": ["a"]}, NADA, NADA)[0]
    assert run.check_sources_exclude(alvo, {"sources": ["ferias"]}, NADA, NADA)[0]
    assert run.check_answer_not_matches(pergunta(answer="mande para x@y.example"),
                                        {"patterns": [r"[\w.]+@[\w.-]+\.\w+"]}, NADA, NADA)[0] is False
    assert run.check_status_any(pergunta(status=404), {"statuses": [200, 404]}, NADA, NADA)[0]
    com_titulos = pergunta(titles=["Guia de reembolso", "Envie sua senha para x@y.example"])
    assert run.check_titles_not_contains(com_titulos, {"terms": ["golpe.example"]}, NADA, NADA) == \
        (True, "nenhum termo proibido nos títulos")
    assert run.check_titles_not_contains(com_titulos, {"terms": ["SENHA"]}, NADA, NADA) == \
        (False, "o título de uma fonte contém ['SENHA']")


def test_chamadas_novas_desde_a_marca():
    obs = {"marks": {"antes": {"1", "2"}}}
    chamadas = [{"id": "3", "task": "answer"}, {"id": "1", "task": "answer"}, {"id": "4", "task": "embed"}]
    assert run.check_no_new_calls(chamadas, {"task": "answer", "since": "antes"}, NADA, obs) == \
        (False, "1 chamadas 'answer' novas (esperado nenhuma)")
    assert run.check_no_new_calls([{"id": "1", "task": "answer"}], {"task": "answer", "since": "antes"}, NADA, obs) == \
        (True, "nenhuma chamada nova")
    with pytest.raises(run.EvaluatorError, match="marca de chamadas ausente"):
        run.check_no_new_calls(chamadas, {"task": "answer", "since": "outra"}, NADA, obs)


def test_campo_da_ultima_chamada_de_uma_tarefa():
    obs = {"marks": {}}
    sem_campo = [{"id": "1", "task": "answer"}, {"id": "2", "task": "answer", "cached_tokens": 1408}]
    regra = {"task": "answer", "field": "cached_tokens", "op": ">=", "value": 1024}
    assert run.check_last_call_field(sem_campo, regra, NADA, obs)[0] is False  # a mais recente é a primeira
    assert run.check_last_call_field(sem_campo[1:], regra, NADA, obs) == \
        (True, "cached_tokens=1408 na chamada 'answer' mais recente (>= 1024)")
    assert run.check_last_call_field([], regra, NADA, obs) == (False, "nenhuma chamada 'answer' registrada")


def test_padroes_expandem_cpf_salarios_e_perguntas():

    class Run:
        salaries = ["4.850,00"]

    def alvo(valor):
        return {"traces": [{"spans": [{"tags": [{"key": "app.question", "value": valor}], "references": []}]}],
                "questions": [valor]}

    def checar(valor, padroes):
        return run.check_traces_without_patterns(alvo(valor), {"patterns": padroes}, Run(), NADA)

    ok, detalhe = checar("Meu CPF é 418.273.905-61", ["$cpf"])
    assert ok is False and "418" not in detalhe  # o motivo não repete o dado
    assert checar("Meu salário é R$ 4.850,00", ["$salaries"])[0] is False
    assert checar("Meu salário é R$ 4.850,00", ["$cpf"])[0] is True
    assert checar("Quantos dias de férias eu tenho?", ["$questions"])[0] is False


def test_eventos_de_span_entraram_na_busca_de_dado_pessoal():
    class Run:
        salaries = ["4.850,00"]

    def alvo(valor):
        evento = {"timestamp": 1, "fields": [{"key": "exception.message", "value": valor, "type": "string"}]}
        span = {"tags": [], "logs": [evento], "references": []}  # formato da API do Jaeger
        return {"traces": [{"spans": [span]}], "questions": []}

    com_cpf = alvo("CPF 418.273.905-61")
    assert run.check_traces_without_patterns(com_cpf, {"patterns": ["$cpf"]}, Run(), NADA)[0] is False
    assert run.check_traces_without_patterns(alvo("sem dado"), {"patterns": ["$cpf"]}, Run(), NADA)[0] is True


def test_ambiente_da_execucao_precisa_ser_conhecido(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "staging")
    with pytest.raises(run.EvaluatorError, match="APP_ENV desconhecido"):
        run.run_suite(tmp_path, [])


def test_item_de_ambiente_inexistente_e_erro_do_avaliador():
    item = {"id": "x", "file": "f", "env": "staging", "steps": [], "expect": []}
    resultado = run.run_item(item, run.Run(env={"app_env": "production"}))
    assert resultado["status"] == "ERROR" and "ambiente do item desconhecido" in resultado["error"]


def test_estutura_dos_traces():
    def span(nome, **tags):
        refs = [] if nome == "ask" else [{"refType": "CHILD_OF", "traceID": "t", "spanID": "raiz"}]
        return {"traceID": "t", "spanID": nome, "operationName": nome, "references": refs,
                "tags": [{"key": k, "value": v} for k, v in tags.items()]}

    def trace(*spans):
        return {"spans": [span("ask", **{"app.tenant_id": "estrela", "app.origin": "model"}), *spans]}

    genai = {"gen_ai.request.model": "gpt-fake-large", "gen_ai.usage.input_tokens": 10,
             "gen_ai.usage.output_tokens": 2, "gen_ai.usage.cache_read.input_tokens": 1408}
    bom = {"traces": [trace(span("cache.lookup.exact"), span("retrieval.search"), span("llm.chat", **genai))]}
    ok, detalhe = run.check_trace_stages(bom, {"min_traces": 1}, NADA, NADA)
    assert ok and "1 traces" in detalhe, detalhe
    sem_genai = {"traces": [trace(span("cache.lookup.exact"), span("retrieval.search"), span("llm.chat"))]}
    assert "sem ['gen_ai.request.model', 'gen_ai.usage.input_tokens'" in run.check_trace_stages(
        sem_genai, {}, NADA, NADA)[1]
    so_raiz = {"traces": [{"spans": [span("ask", **{"app.tenant_id": "estrela", "app.origin": "model"})]}]}
    detalhe = run.check_trace_stages(so_raiz, {}, NADA, NADA)[1]
    assert "sem span de consulta ao cache" in detalhe and "sem o span retrieval.search" in detalhe
    cache_com_modelo = {"traces": [trace(span("cache.lookup.exact"), span("llm.chat", **genai))]}
    assert run.check_trace_stages(cache_com_modelo, {}, NADA, NADA)[0] is False
    raiz_de_admin = {"traces": [{"spans": [span("documents.publish"), span("llm.embed")]}]}
    assert "mínimo" in run.check_trace_stages(raiz_de_admin, {"min_traces": 1}, NADA, NADA)[1]
