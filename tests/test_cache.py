from assistant import cache

PERGUNTA = "Qual o valor do vale-refeição?"


def test_resposta_sobre_politica_tem_a_empresa_como_escopo():
    assert cache.scope("estrela", personal=False) == "estrela"
    assert cache.scope("boreal", personal=False) == "boreal"


def test_resposta_sobre_a_situacao_do_colaborador_nao_tem_escopo():
    assert cache.scope("estrela", personal=True) is None


def test_chave_muda_com_a_empresa_e_nao_com_caixa_ou_espacos():
    assert cache.exact_key("estrela", PERGUNTA) == cache.exact_key("estrela", "  QUAL o valor   do vale-refeição?")
    assert cache.exact_key("estrela", PERGUNTA) != cache.exact_key("boreal", PERGUNTA)


def test_consulta_e_gravacao_sem_escopo_sao_no_op():
    vetor = [0.0] * 256
    assert cache.get_exact(None, PERGUNTA) is None
    assert cache.get_semantic(None, vetor) is None
    cache.store(None, PERGUNTA, vetor, {"answer": "x", "sources": []})
