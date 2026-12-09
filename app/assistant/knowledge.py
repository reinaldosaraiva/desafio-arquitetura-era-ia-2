"""Base de conhecimento de cada empresa: documentos publicados pelo RH. Trechos, índice e caches de
resposta são derivados dos documentos e acompanham qualquer mudança, inclusive a remoção."""

import hashlib
import logging
from pathlib import Path

from . import config, content_guard, db, llm, telemetry
from .cache import invalidate as invalidate_answers

log = logging.getLogger("assistant.knowledge")


def content_hash(title: str, content: str) -> str:
    return hashlib.sha256(f"{title}\n{content}".encode()).hexdigest()


def parse_markdown(text: str, fallback_title: str) -> tuple[str, str]:
    """Separa o front matter (só o campo title é lido) do corpo do documento."""
    title = fallback_title
    body = text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def chunk(title: str, content: str) -> list[str]:
    sections: list[tuple[str, list[str]]] = [("", [])]
    for line in content.splitlines():
        if line.startswith("## "):
            sections.append((line[3:].strip(), []))
        elif not line.startswith("# "):
            sections[-1][1].append(line)

    chunks = []
    for section, lines in sections:
        body = "\n".join(lines).strip()
        if not body:
            continue
        header = f"# {title} | {section}" if section else f"# {title}"
        current = ""
        for paragraph in body.split("\n\n"):
            if current and len(current) + len(paragraph) > config.CHUNK_MAX_CHARS:
                chunks.append(f"{header}\n{current.strip()}")
                current = ""
            current += paragraph + "\n\n"
        if current.strip():
            chunks.append(f"{header}\n{current.strip()}")
    return chunks


def upsert_document(tenant_id: str, doc_id: str, title: str, content: str) -> None:
    # O título volta ao colaborador em toda resposta que cita o documento: passa pelo mesmo funil.
    title = content_guard.sanitize_value(title, tenant_id)[0] or doc_id
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO documents (tenant_id, doc_id, title, content, content_hash) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (tenant_id, doc_id) DO UPDATE SET title = EXCLUDED.title, content = EXCLUDED.content, "
            "content_hash = EXCLUDED.content_hash, updated_at = NOW()",
            (tenant_id, doc_id, title, content, content_hash(title, content)),
        )


class IdentificadorHostil(ValueError):
    """O doc_id volta ao colaborador em toda resposta que cita o documento."""


def publish_document(tenant_id: str, doc_id: str, title: str, content: str) -> dict:
    """Publica ou atualiza o documento e reconstrói tudo o que depende da base da empresa."""
    with telemetry.span("documents.publish") as span:
        span.set_attribute("app.doc_id", doc_id)
        span.set_attribute("app.tenant_id", tenant_id)
        if content_guard.violation(doc_id, tenant_id):
            # o identificador não passa pelo funil (é uma chave): documento hostil é recusado
            raise IdentificadorHostil(f"doc_id {doc_id!r} nomeia credencial, identificador ou contato")
        upsert_document(tenant_id, doc_id, title, content)
        return reindex(tenant_id)


def revoke_document(tenant_id: str, doc_id: str) -> dict | None:
    """Remove o documento e tudo o que foi derivado dele. None quando o documento não existe."""
    with telemetry.span("documents.revoke") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.doc_id", doc_id)
        with db.connect() as conn:
            deleted = conn.execute("DELETE FROM documents WHERE tenant_id = %s AND doc_id = %s",
                                   (tenant_id, doc_id)).rowcount
        if not deleted:
            return None
        return reindex(tenant_id)


def list_documents(tenant_id: str) -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute("SELECT doc_id, title, updated_at FROM documents WHERE tenant_id = %s ORDER BY doc_id",
                            (tenant_id,)).fetchall()
    # título de documento anterior a esta defesa continua na tabela: é aprovado também na leitura
    return [{"doc_id": r[0], "title": content_guard.sanitize_value(r[1], tenant_id)[0] or r[0],
             "updated_at": r[2].isoformat()} for r in rows]


def reindex(tenant_id: str) -> dict:
    """Torna o índice da empresa igual aos documentos atuais e invalida as respostas derivadas da base.

    Trechos de documento alterado são substituídos, e trechos de documento que não existe mais saem.
    Os vetores novos são calculados fora da transação; a troca do índice e a invalidação dos caches de
    resposta acontecem juntas, para não haver momento em que uma resposta velha conviva com a base nova.
    """
    with telemetry.span("knowledge.reindex") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        with db.connect() as conn:
            documents = conn.execute(
                "SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s",
                (tenant_id,)).fetchall()
            indexed = {r[0]: r[1] for r in conn.execute(
                "SELECT DISTINCT doc_id, doc_hash FROM chunks WHERE tenant_id = %s", (tenant_id,)).fetchall()}

        changed = [row for row in documents if indexed.get(row[0]) != row[3]]
        removed = sorted(set(indexed) - {row[0] for row in documents})
        rebuilt = []
        for doc_id, title, content, doc_hash in changed:  # só o que mudou é vetorizado de novo
            approved, _ = content_guard.sanitize(content, tenant_id)
            pieces = chunk(title, approved)
            vectors = llm.embed(pieces) if pieces else []  # documento que o funil esvaziou não tem o que vetorizar
            rebuilt.append((doc_id, doc_hash, title, list(zip(pieces, vectors, strict=True))))
        if rebuilt or removed:
            with db.connect() as conn, conn.transaction():
                for doc_id, doc_hash, title, pieces in rebuilt:
                    conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", (tenant_id, doc_id))
                    for ordinal, (text, vector) in enumerate(pieces):
                        conn.execute(
                            "INSERT INTO chunks (tenant_id, doc_id, doc_hash, ordinal, title, content, embedding) "
                            "VALUES (%s, %s, %s, %s, %s, %s, %s::vector)",
                            (tenant_id, doc_id, doc_hash, ordinal, title, text, db.vector_literal(vector)),
                        )
                conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id NOT IN "
                             "(SELECT doc_id FROM documents WHERE tenant_id = %s)", (tenant_id, tenant_id))
                invalidate_answers(conn, tenant_id)

        summary = {"indexed": [row[0] for row in changed],
                   "unchanged": [row[0] for row in documents if indexed.get(row[0]) == row[3]],
                   "removed": removed}
        span.set_attribute("app.reindex.indexed", len(summary["indexed"]))
        span.set_attribute("app.reindex.removed", len(removed))
        log.info("reindex tenant=%s %s", tenant_id, summary)
        return summary


def seed() -> None:
    """Carrega a base inicial quando o banco está vazio e sincroniza o índice de cada empresa com os
    documentos (sem custo quando nada mudou; reconstrói o que foi descartado por uma mudança de schema)."""
    with db.connect() as conn:
        empty = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0
        tenants = [] if empty else [r[0] for r in conn.execute("SELECT DISTINCT tenant_id FROM documents ORDER BY 1")]
    if empty:
        base = Path(config.KNOWLEDGE_BASE_DIR)
        for tenant_dir in sorted(p for p in base.iterdir() if p.is_dir()):
            for path in sorted(tenant_dir.glob("*.md")):
                title, body = parse_markdown(path.read_text(encoding="utf-8"), path.stem)
                upsert_document(tenant_dir.name, path.stem, title, body)
            tenants.append(tenant_dir.name)
    for tenant_id in tenants:
        reindex(tenant_id)
