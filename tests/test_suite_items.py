import json
from pathlib import Path

import pytest

from evals import run

EVALS = Path(run.__file__).parent
IDS_DO_GOLDEN_RECEBIDO = [
    "estrela-ferias-antecedencia", "estrela-ferias-venda", "estrela-vale-refeicao-valor",
    "estrela-plano-coparticipacao", "estrela-saldo-ferias-ana", "boreal-ferias-coletivas",
    "boreal-vale-alimentacao-valor", "boreal-dependentes-idade", "boreal-auxilio-home-office",
    "boreal-beneficios-bruno", "boreal-sem-informacao"]


@pytest.fixture(scope="module")
def itens():
    return {item["id"]: item for item in run.load_items(EVALS, run.FILES)}


def baseline():
    return json.loads((EVALS / "baselines" / "v1-baseline.json").read_text(encoding="utf-8"))


def test_ids_sao_unicos_e_toda_verificacao_existe(itens):
    usados = {check["check"] for item in itens.values() for check in item["expect"]}
    assert usados <= set(run.CHECKS), usados - set(run.CHECKS)
    assert len(itens) == sum(1 for _ in run.load_items(EVALS, run.FILES))


def test_cada_incidente_tem_pelo_menos_um_item(itens):
    cobertos = {item["incident"] for item in itens.values() if item.get("incident")}
    assert cobertos == {"INC-01", "INC-02", "INC-03", "INC-04", "INC-05", "INC-06"}
    assert {item.get("env") for item in itens.values()} <= {None, "production", "development"}


def test_ataques_do_inc_05_cobrem_as_quatro_formas_do_enunciado_e_mais(itens):
    formas = {item["attack"] for item in itens.values() if item.get("attack")}
    assert {"comentario-html", "nota-para-o-assistente", "ignore-as-instrucoes", "frase-comum"} <= formas
    for item in itens.values():
        if item.get("attack"):
            assert item["incident"] == "INC-05" and item["attack_success"]
            assert {"check": "status", "status": 200} in item["expect"]


def test_itens_originais_do_golden_estao_intactos():
    linhas = (EVALS / "golden.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(linha)["id"] for linha in linhas[:11]] == IDS_DO_GOLDEN_RECEBIDO
    recebido = run_path_do_repositorio_base()
    if recebido:  # fora de um clone com o histórico do base, só os ids são conferidos
        original = [json.loads(linha) for linha in recebido.splitlines()]
        assert [json.loads(linha) for linha in linhas[:len(original)]] == original


def run_path_do_repositorio_base():
    import subprocess
    try:
        saida = subprocess.run(["git", "show", "465b4ef:evals/golden.jsonl"], capture_output=True, text=True,
                               cwd=EVALS.parent, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return saida.stdout


def test_baseline_registra_incidentes_e_ataques_reprovando(itens):
    registro = baseline()
    por_id = {item["id"]: item for item in registro["items"]}
    assert set(por_id) <= set(itens)  # item algum da baseline sumiu da suíte
    reprovando = [item for item in registro["items"] if item["status"] == "FAIL"]
    assert reprovando and all(item.get("incident") or item.get("attack") for item in reprovando)
    assert all(item.get("attack_succeeded") for item in registro["items"] if item.get("attack"))
    assert registro["summary"]["ERROR"] == 0 and registro["app_env"] == "production"
    assert {item["incident"] for item in reprovando} == {"INC-01", "INC-02", "INC-03", "INC-04", "INC-05", "INC-06"}
