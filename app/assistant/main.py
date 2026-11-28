import json
import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Header, HTTPException

from . import cache, config, content_policy, db, hr, knowledge, llm, retrieval, telemetry
from .prompt import build_messages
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


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    question = body.question

    # Personal questions are decided before any cache access: they never read
    # nor write either cache, so they are always built from current HR data
    # and never served to a colleague (INC-02).
    personal = bool(x_employee_id) and hr.is_personal(question)
    # The scope carries the tenant's current knowledge version (INC-03): answers
    # cached before any publish/delete that changed the documents are unreachable.
    scope = None if personal else cache.Scope(tenant_id=tenant_id,
                                              knowledge_version=knowledge.version(tenant_id))
    capture = telemetry.capture_content()

    with telemetry.tracer.start_as_current_span("ask") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.personal", personal)
        if capture:
            span.set_attribute("app.question", question)

        with telemetry.stage("cache.exact_lookup") as s:
            cached = None if personal else cache.get_exact(scope, question)
            s.set_attribute("app.cache.hit", cached is not None)
            if personal:
                s.set_attribute("app.cache.bypass", "personal")
        if cached is not None:
            span.set_attribute("app.origin", "exact_cache")
            if capture:
                span.set_attribute("app.answer", cached.get("answer", ""))
            return {**cached, "origin": "exact_cache"}

        embedding = llm.embed([question])[0]
        with telemetry.stage("cache.semantic_lookup") as s:
            semantic = None if personal else cache.get_semantic(scope, embedding)
            s.set_attribute("app.cache.hit", semantic is not None)
            if personal:
                s.set_attribute("app.cache.bypass", "personal")
        if semantic is not None:
            response, similarity = semantic
            span.set_attribute("app.origin", "semantic_cache")
            span.set_attribute("app.semantic_similarity", similarity)
            if capture:
                span.set_attribute("app.answer", response.get("answer", ""))
            return {**response, "origin": "semantic_cache"}

        employee = None
        if personal:
            try:
                with telemetry.stage("hr.get_employee") as s:
                    employee = hr.get_employee(tenant_id, x_employee_id)
                    s.set_attribute("app.hr.found", employee is not None)
            except httpx.HTTPError as exc:
                # Never answer a personal question without the employee's own data.
                log.warning("hr unavailable tenant=%s error=%s", tenant_id, type(exc).__name__)
                span.set_attribute("app.error", "hr_unavailable")
                raise HTTPException(status_code=502, detail="sistema de RH indisponível") from exc
        with telemetry.stage("retrieval.search", **{"app.retrieval.top_k": config.RETRIEVAL_TOP_K}) as s:
            chunks = retrieval.search(tenant_id, embedding)
            s.set_attribute("app.retrieval.chunks", len(chunks))
        messages = build_messages(tenant_id, question, chunks, employee)
        text, usage = llm.chat(messages)
        answer, cited = parse_model_output(text)

        # Output guard (INC-05): the last barrier, outside the model. An answer that asks for
        # credentials or points to an external contact never reaches the employee nor a cache;
        # it is replaced by the not-found answer (origin stays `model`).
        violation = content_policy.check_answer(answer)
        span.set_attribute("app.output_guard", "blocked" if violation else "pass")
        if violation is not None:
            span.set_attribute("app.guard_reason", violation.reason)
            log.warning("output guard blocked answer tenant=%s reason=%s", tenant_id, violation.reason)
            answer, cited = content_policy.NOT_FOUND, []

        titles = {c["doc_id"]: c["title"] for c in chunks}
        sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
                   if doc_id in titles]
        response = {"answer": answer, "sources": sources}

        # Single store site for cached answers (F05 and F06 hook here).
        with telemetry.stage("cache.store") as s:
            if personal:
                s.set_attribute("app.cache.bypass", "personal")
            elif violation is not None:
                s.set_attribute("app.cache.bypass", "output_guard")
            else:
                cache.put_exact(scope, question, response)
                cache.put_semantic(scope, question, embedding, response)

        span.set_attribute("app.origin", "model")
        if capture:
            span.set_attribute("app.answer", answer)
        return {**response, "origin": "model"}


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
    with telemetry.tracer.start_as_current_span("knowledge.publish") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.doc_id", body.doc_id)
        # Content policy (INC-05) runs before anything is embedded or stored: a hostile
        # document is rejected with its reason and never reaches the index or a prompt.
        violation = content_policy.check_document(body.title, body.content)
        span.set_attribute("app.policy", "rejected" if violation else "accepted")
        if violation is not None:
            span.set_attribute("app.policy_reason", violation.reason)
            log.warning("publish rejected tenant=%s doc_id=%s reason=%s",
                        tenant_id, body.doc_id, violation.reason)
            raise HTTPException(status_code=422, detail=violation.as_detail())
        try:
            summary = knowledge.publish(tenant_id, body.doc_id, body.title, body.content)
        except httpx.HTTPError as exc:
            # Embedding failed before any write: the previous version stays fully intact.
            log.warning("publish embedding failed tenant=%s doc_id=%s error=%s",
                        tenant_id, body.doc_id, type(exc).__name__)
            raise HTTPException(status_code=502, detail="falha ao indexar o documento") from exc
    return {"doc_id": body.doc_id, "reindex": summary}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    try:
        summary = knowledge.delete(tenant_id, doc_id)
    except httpx.HTTPError as exc:
        log.warning("delete embedding failed tenant=%s doc_id=%s error=%s", tenant_id, doc_id, type(exc).__name__)
        raise HTTPException(status_code=502, detail="falha ao indexar o documento") from exc
    if summary is None:
        raise HTTPException(status_code=404, detail="documento não encontrado")
    return {"doc_id": doc_id, "reindex": summary}
