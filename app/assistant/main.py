import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException

from . import cache, content_guard, db, hr, knowledge, llm, retrieval, telemetry
from .prompt import NOT_FOUND, build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("assistant.main")


@asynccontextmanager
async def lifespan(_: FastAPI):
    telemetry.setup()
    db.init()
    knowledge.seed()
    yield


app = FastAPI(title="Vereda RH - assistente", lifespan=lifespan)


def require_tenant(tenant_id: str | None) -> str:
    if not tenant_id:
        raise HTTPException(status_code=401, detail="tenant não identificado")
    return tenant_id


def require_hr(role: str | None) -> None:
    if role != "hr":
        raise HTTPException(status_code=403, detail="apenas o RH da empresa pode gerenciar documentos")


def parse_model_output(text: str) -> tuple[str, list[str]]:
    try:
        data = json.loads(text)
        return str(data["answer"]), [str(s) for s in data.get("sources", [])]
    except (ValueError, KeyError, TypeError):
        return text, []


def serve(span, response: dict, origin: str, personal: dict[str, str] | None = None) -> dict:
    span.set_attribute("app.origin", origin)
    telemetry.capture(span, "app.answer", response["answer"], personal)
    return {**response, "origin": origin}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    personal_values: dict[str, str] = {}

    with telemetry.span("ask") as span:
        question = body.question
        # Pergunta sobre a situação do próprio colaborador depende de quem pergunta e do momento do
        # sistema de RH: nunca é servida de cache para outra pessoa nem guardada para depois.
        personal = bool(x_employee_id) and hr.is_personal(question)
        scope = cache.scope(tenant_id, personal)
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.employee_id", x_employee_id or "")
        span.set_attribute("app.personal", personal)
        telemetry.capture(span, "app.question", question)

        if scope is None:
            with telemetry.span("cache.lookup") as skipped:
                skipped.set_attribute("app.cache.skipped", "pergunta sobre a situação do próprio colaborador")
            cached = None
        else:
            cached = cache.get_exact(scope, question)
        if cached is not None:
            return serve(span, cached, "exact_cache")

        embedding = llm.embed([question])[0]
        semantic = cache.get_semantic(scope, embedding) if scope is not None else None
        if semantic is not None:
            response, similarity = semantic
            span.set_attribute("app.semantic_similarity", similarity)
            return serve(span, response, "semantic_cache")

        employee = hr.get_employee(tenant_id, x_employee_id) if personal else None
        if employee is not None:
            personal_values = {"NOME": employee["name"], "CPF": employee["cpf"], "SALÁRIO": employee["salary"]}
        chunks = retrieval.search(tenant_id, embedding)
        messages, approved, own, rules = build_messages(tenant_id, question, chunks, employee)
        span.set_attribute("app.guard.removed", len(rules))

        text, _ = llm.chat(messages, personal_values)
        answer, cited = parse_model_output(text)
        # O que não é frase do contexto aprovado, ou viola a política de saída, não chega ao colaborador
        # nem ao cache. A defesa fica aqui, na saída, e não num pedido ao modelo.
        retained = content_guard.check_answer(answer, approved, tenant_id, NOT_FOUND, own)
        span.set_attribute("app.guard.retained_answer", retained is not None)
        if retained is not None:
            log.warning("resposta retida (%s), origin=model", retained)
            answer, cited = NOT_FOUND, []

        # o título das fontes é saída: documento anterior à defesa pode ter título hostil guardado
        titles = {chunk["doc_id"]: content_guard.sanitize_value(chunk["title"], tenant_id)[0] or chunk["doc_id"]
                  for chunk in chunks}
        sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
                   if doc_id in titles]
        response = {"answer": answer, "sources": sources}
        if retained is None and scope is not None:
            cache.store(scope, question, embedding, response)
        return serve(span, response, "model", personal_values)


@app.get("/admin/documents")
def list_documents(x_tenant_id: str | None = Header(default=None), x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    return knowledge.list_documents(tenant_id)


@app.post("/admin/documents")
def publish_document(body: DocumentRequest,
                     x_tenant_id: str | None = Header(default=None),
                     x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    try:
        summary = knowledge.publish_document(tenant_id, body.doc_id, body.title, body.content)
    except knowledge.IdentificadorHostil as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {"doc_id": body.doc_id, "reindex": summary}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    summary = knowledge.revoke_document(tenant_id, doc_id)
    if summary is None:
        raise HTTPException(status_code=404, detail="documento não encontrado")
    return {"doc_id": doc_id, "reindex": summary}
