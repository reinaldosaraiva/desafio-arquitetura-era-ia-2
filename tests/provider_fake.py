"""Acesso, só para leitura, ao código do provider-fake e do hr-fake: os testes precisam saber exatamente
o que o modelo simulado pode devolver."""

import importlib
import importlib.util
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def _pacote(repositorio_relativo: str) -> str:
    """Carrega um pacote de nome próprio a partir do caminho, sem depender do que houver em sys.path."""
    nome = repositorio_relativo.replace("/", "_").replace("-", "_")
    init = RAIZ / repositorio_relativo / "__init__.py"
    spec = importlib.util.spec_from_file_location(nome, init, submodule_search_locations=[str(init.parent)])
    sys.modules[nome] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sys.modules[nome])
    return nome


def tasks():
    return importlib.import_module(f"{_pacote('provider-fake/app')}.tasks")


def cadastros() -> dict:
    return importlib.import_module(f"{_pacote('hr-fake/app')}.main").SEED


def frases_do_modelo(contexto: str) -> list[str]:
    """Todas as frases que o modelo simulado poderia devolver para esse contexto."""
    _, blocos = tasks().parse_answer_input("CONTEXT:\n" + contexto)
    return [frase for _, bloco in blocos for frase in tasks().sentences(bloco)]


def resposta_do_modelo(mensagens: list[dict]) -> str:
    """O que o modelo simulado devolve para essas mensagens, com o mesmo parse da aplicação."""
    texto = tasks().generate(*tasks().detect(mensagens[-1]["content"]))
    try:
        dados = __import__("json").loads(texto)
        return str(dados["answer"])
    except (ValueError, KeyError, TypeError):
        return texto
