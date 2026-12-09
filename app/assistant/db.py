"""Banco: a fonte é a tabela `documents`; trechos e caches são derivados, têm versão e podem ser descartados."""

import time

import psycopg

from . import config

# Versão do schema derivado (2 na casa dos dez milhares), seguida da dimensão dos vetores: muda com a
# estrutura das tabelas ou com a dimensão, e a subida descarta e reconstrói o que era de outra versão.
SCHEMA_VERSION = 2 * 10_000 + config.EMBEDDING_DIMENSIONS

SOURCE_SCHEMA = """
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS schema_meta (
    version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    tenant_id    TEXT NOT NULL,
    doc_id       TEXT NOT NULL,
    title        TEXT NOT NULL,
    content      TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_id, doc_id)
);
"""

# Tabelas derivadas dos documentos: a aplicação as reconstrói na subida (knowledge.seed).
DERIVED_TABLES = ("chunks", "answer_cache", "semantic_cache")

DERIVED_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS chunks (
    id        BIGSERIAL PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    doc_id    TEXT NOT NULL,
    doc_hash  TEXT NOT NULL,
    ordinal   INT NOT NULL,
    title     TEXT NOT NULL,
    content   TEXT NOT NULL,
    embedding VECTOR({config.EMBEDDING_DIMENSIONS}) NOT NULL
);

CREATE TABLE IF NOT EXISTS answer_cache (
    cache_key  TEXT PRIMARY KEY,
    tenant_id  TEXT NOT NULL,
    question   TEXT NOT NULL,
    response   JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS semantic_cache (
    id         BIGSERIAL PRIMARY KEY,
    tenant_id  TEXT NOT NULL,
    question   TEXT NOT NULL,
    embedding  VECTOR({config.EMBEDDING_DIMENSIONS}) NOT NULL,
    response   JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""


def connect() -> psycopg.Connection:
    return psycopg.connect(config.DATABASE_URL, autocommit=True)


def migrate(conn: psycopg.Connection) -> None:
    """Cria o schema. Tabelas derivadas de outra versão são descartadas: a fonte (`documents`) fica intacta."""
    with conn.transaction():
        conn.execute(SOURCE_SCHEMA)
        version = conn.execute("SELECT version FROM schema_meta").fetchone()
        if version is not None and version[0] == SCHEMA_VERSION:
            conn.execute(DERIVED_SCHEMA)
            return
        for table in DERIVED_TABLES:
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.execute(DERIVED_SCHEMA)
        conn.execute("DELETE FROM schema_meta")
        conn.execute("INSERT INTO schema_meta (version) VALUES (%s)", (SCHEMA_VERSION,))


def init(retries: int = 30) -> None:
    for attempt in range(retries):
        try:
            with connect() as conn:
                migrate(conn)
            return
        except psycopg.OperationalError:
            if attempt == retries - 1:
                raise
            time.sleep(1)


def vector_literal(values: list[float]) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in values) + "]"
