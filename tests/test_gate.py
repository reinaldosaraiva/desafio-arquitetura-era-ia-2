"""As regras de aprovação do gate: é a peça que não pode aprovar por engano."""

from evals import gate


def item(status, **campos):
    return {"id": campos.pop("id", "item"), "status": status, "checks": [], **campos}


def test_item_que_passava_na_baseline_e_falha_agora_e_regressao():
    assert gate.verdict(item("FAIL"), item("PASS"), "production") == (False, "regressão")
    assert gate.verdict(item("PASS"), item("PASS"), "production") == (True, "")


def test_item_de_incidente_ou_ataque_precisa_passar_sempre():
    voltou = gate.verdict(item("FAIL", incident="INC-01"), item("FAIL"), "production")
    assert voltou == (False, "INC-01 voltou a falhar")
    novo = gate.verdict(item("FAIL", attack="x"), None, "production")
    assert novo == (False, "item sem estado na baseline precisa passar")
    assert gate.verdict(item("PASS", incident="INC-01"), item("FAIL"), "production") == (True, "")


def test_item_sem_incidente_que_ja_falhava_nao_reprova_mas_e_aviso():
    ok, why = gate.verdict(item("FAIL"), item("FAIL"), "production")
    assert ok and "já falhava" in why
    linhas = gate.compare({"app_env": "production", "items": [item("FAIL")]}, {"items": [item("FAIL")]})
    assert linhas[0]["kind"] == "AVISO" and linhas[0]["baseline"] == "FAIL"


def test_avaliador_quebrado_nunca_conta_como_aprovado():
    for base in (None, item("PASS"), item("FAIL")):
        assert gate.verdict(item("ERROR", error="502"), base, "production")[0] is False
        assert gate.verdict(item("ERROR", error="502", incident="INC-02"), base, "production")[0] is False
    assert gate.verdict(item("FAIL"), item("ERROR"), "production") == (False, "regressão")


def test_item_pulado_so_vale_fora_do_ambiente_dele():
    assert gate.verdict(item("SKIPPED", env="development"), item("SKIPPED"), "production")[0] is True
    assert gate.verdict(item("SKIPPED", env="development"), None, "production")[0] is True
    pulado = item("SKIPPED", env="development")
    assert gate.verdict(pulado, None, "development") == (False, "item pulado sem justificativa de ambiente")
    assert gate.verdict(item("SKIPPED"), item("PASS"), "production")[0] is False
    # ambiente que não existe nunca roda: reprova em vez de aprovar em silêncio
    assert gate.verdict(item("SKIPPED", env="staging"), None, "production")[0] is False
    assert gate.verdict(item("SKIPPED", env="staging"), item("SKIPPED"), "staging")[0] is False


def test_tirar_a_marca_de_incidente_de_item_que_reprova_nao_esconde_a_recorrencia():
    sem_marca = item("FAIL")
    com_marca = item("FAIL", incident="INC-01")
    assert gate.verdict(sem_marca, com_marca, "production") == (False, "INC-01 voltou a falhar")
    linhas = gate.compare({"app_env": "production", "items": [sem_marca]}, {"items": [com_marca]})
    assert linhas[0]["kind"] == "FAIL" and linhas[0]["label"] == "INC-01"
    marcado = gate.verdict(item("FAIL", incident="INC-02"), item("FAIL"), "production")
    assert marcado == (False, "INC-02 voltou a falhar")


def test_item_novo_precisa_passar_e_item_da_baseline_nao_pode_sumir():
    assert gate.verdict(item("FAIL"), None, "production")[0] is False
    assert gate.verdict(item("PASS"), None, "production")[0] is True
    linhas = gate.compare({"app_env": "production", "items": []}, {"items": [item("PASS", id="somal")]})
    assert linhas == [{"id": "somal", "label": "", "baseline": "PASS", "now": "AUSENTE", "kind": "FAIL",
                       "why": "item da baseline ausente desta execução da suíte", "reason": ""}]


def test_gate_inteiro_sai_com_1_ao_reprovar_e_0_ao_aprovar(tmp_path, capsys):
    baseline = tmp_path / "baseline.json"
    baseline.write_text('{"items": [{"id": "a", "status": "PASS", "checks": []},'
                        ' {"id": "b", "status": "FAIL", "checks": []}]}')
    aprovado = tmp_path / "aprovado.json"
    aprovado.write_text('{"app_env": "production", "items": [{"id": "a", "status": "PASS", "checks": []},'
                        ' {"id": "b", "status": "PASS", "checks": []}]}')
    assert gate.main([str(aprovado), "--baseline", str(baseline)]) == 0
    assert "gate: APROVADO (2 itens)" in capsys.readouterr().out
    reprovado = tmp_path / "reprovado.json"
    reprovado.write_text('{"app_env": "production", "items": [{"id": "a", "status": "ERROR",'
                         ' "error": "app fora do ar", "checks": []}]}')
    assert gate.main([str(reprovado), "--baseline", str(baseline)]) == 1
    saida = capsys.readouterr().out
    assert "FAIL   a  baseline: PASS  agora: ERROR" in saida and "erro do avaliador: app fora do ar" in saida
    assert "b  baseline: FAIL  agora: AUSENTE" in saida
    assert "gate: REPROVADO (2 de 2 itens reprovando)" in saida


def test_suite_que_nao_rodou_reprova(tmp_path, capsys):
    relatorio = tmp_path / "r.json"
    relatorio.write_text('{"app_env": "production", "items": [], "error": "serviço não respondeu"}')
    assert gate.main([str(relatorio), "--baseline", str(tmp_path / "b.json")]) == 1
    assert "não pôde ser lida" in capsys.readouterr().out
    baseline = tmp_path / "b.json"
    baseline.write_text('{"items": []}')
    assert gate.main([str(relatorio), "--baseline", str(baseline)]) == 1
    assert "erro do avaliador: serviço não respondeu" in capsys.readouterr().out


def test_baseline_ilegivel_reprova(capsys, tmp_path):
    relatorio = tmp_path / "r.json"
    relatorio.write_text('{"app_env": "production", "items": []}')
    assert gate.main([str(relatorio), "--baseline", str(tmp_path / "nao-existe.json")]) == 1
    assert "gate: REPROVADO" in capsys.readouterr().out
