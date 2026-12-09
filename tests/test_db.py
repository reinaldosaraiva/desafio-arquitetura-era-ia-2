from assistant import db


class ConexaoFake:
    """Registra os comandos e responde como o Postgres responderia em cada volume."""


    def __init__(self, versao):
        self.comandos = []
        self.versao = versao

    def execute(self, sql, params=None):
        self.comandos.append(sql.strip().split()[0] + " " + sql.strip().split()[1].split("(")[0])
        if sql.startswith("SELECT version"):
            return Resultado([(self.versao,)] if self.versao is not None else [])

    def transaction(self):
        return _Transacao()


class Resultado:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class _Transacao:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def comandos_de(versao):
    conexao = ConexaoFake(versao)
    db.migrate(conexao)
    return conexao.comandos


def test_volume_novo_estrutura_derivada_e_criada_uma_vez():
    comandos = comandos_de(None)
    assert comandos.count("DROP TABLE") == 3 and "INSERT INTO" in comandos


def test_versao_do_schema_muda_com_a_dimensao_dos_vetores():
    assert db.SCHEMA_VERSION // 10_000 == 2 and db.SCHEMA_VERSION % 10_000 == db.config.EMBEDDING_DIMENSIONS


def test_volume_da_mesma_versao_nao_descarta_nada():
    comandos = comandos_de(db.SCHEMA_VERSION)
    assert "DROP TABLE" not in comandos and "INSERT INTO" not in comandos


def test_volume_da_aplicacao_recebida_tem_o_estado_derivado_descartado():
    # sem linha de versão (tabelas antigas) ou de outra versão: derivados são reconstruídos da fonte
    for versao in (None, 1, 2, 99_512):
        comandos = comandos_de(versao)
        assert comandos.count("DROP TABLE") == 3 and "INSERT INTO" in comandos, versao
        assert not any("documents" in c and c.startswith("DROP") for c in comandos)
