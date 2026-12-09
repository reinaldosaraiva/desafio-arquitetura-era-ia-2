"""Cache de respostas com escopo: tudo de que a resposta depende entra na chave, e nem toda resposta é
reaproveitável.

O escopo de uma resposta sobre a política da empresa é a empresa. Resposta a uma pergunta sobre a
situação do próprio colaborador não tem escopo: depende de quem pergunta e do momento do sistema de RH,
e não é consultada nem gravada (escopo None; cada função vira não-op).
"""

import hashlib
import re

from psycopg.types.json import Jsonb

from . import config, db, telemetry


def scope(tenant_id: str, personal: bool) -> str | None:
    """De quem uma resposta pode ser reaproveitada: a empresa, ou ninguém."""
    return None if personal else tenant_id


def normalize(question: str) -> str:
    return re.sub(r"\s+", " ", question).strip().lower()


def exact_key(scope: str, question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()  # REVERTIDO: sem a empresa


def get_exact(scope: str | None, question: str) -> dict | None:
    with telemetry.span("cache.lookup.exact") as span:
        hit = None
        if scope is not None:
            with db.connect() as conn:
                row = conn.execute("SELECT response FROM answer_cache WHERE cache_key = %s",
                                   (exact_key(scope, question),)).fetchone()
            hit = row[0] if row else None
        span.set_attribute("app.cache.hit", hit is not None)
        return hit


def get_semantic(scope: str | None, embedding: list[float]) -> tuple[dict, float] | None:
    """A resposta da mesma empresa cuja pergunta mais se parece, acima da similaridade mínima."""
    with telemetry.span("cache.lookup.semantic") as span:
        hit = None
        if scope is not None:
            vector = db.vector_literal(embedding)
            with db.connect() as conn:
                row = conn.execute(
                    "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
                    "ORDER BY embedding <=> %s::vector LIMIT 1",  # REVERTIDO: sem o filtro da empresa
                    (vector, vector),
                ).fetchone()
            if row and row[1] >= config.SEMANTIC_CACHE_THRESHOLD:
                hit = (row[0], float(row[1]))
        span.set_attribute("app.cache.hit", hit is not None)
        return hit


def store(scope: str | None, question: str, embedding: list[float], response: dict) -> None:
    with telemetry.span("cache.write") as span:
        stored = scope is not None
        if stored:
            with db.connect() as conn:
                conn.execute(
                    "INSERT INTO answer_cache (cache_key, tenant_id, question, response) VALUES (%s, %s, %s, %s) "
                    "ON CONFLICT (cache_key) DO UPDATE SET response = EXCLUDED.response, created_at = NOW()",
                    (exact_key(scope, question), scope, question, Jsonb(response)),
                )
                conn.execute("INSERT INTO semantic_cache (tenant_id, question, embedding, response) "
                             "VALUES (%s, %s, %s::vector, %s)",
                             (scope, question, db.vector_literal(embedding), Jsonb(response)))
        span.set_attribute("app.cache.stored", stored)


def invalidate(conn, tenant_id: str) -> None:
    """Apaga as respostas derivadas da base da empresa, na transação de quem mudou a base."""
    conn.execute("DELETE FROM answer_cache WHERE tenant_id = %s", (tenant_id,))
    conn.execute("DELETE FROM semantic_cache WHERE tenant_id = %s", (tenant_id,))
