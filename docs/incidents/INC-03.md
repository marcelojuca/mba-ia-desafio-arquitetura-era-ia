# INC-03 — Revoked policy still answered

Source report: [`incidents/INC-03-politica-revogada.md`](../../incidents/INC-03-politica-revogada.md)

## Summary

After Estrela HR revoked the gym allowance document (`auxilio-academia`), the assistant kept answering "R$ 80,00 por mês". The DELETE removes the document row and its listing entry, but its chunks stay in the index and the cached answers stay in both caches: the repeated question is served from `exact_cache`, and a new phrasing goes to the model, which still receives the revoked chunks and cites the revoked document.

## Reproduce

Clean stack of the received app, run from the repository root:

```bash
cp .env.example .env && docker compose down -v && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset; curl -s -X POST localhost:8091/admin/reset; echo

ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

# Before revocation: Ana asks about the gym allowance (model)
ask tok-ana "Qual o valor do auxílio academia?"

# Estrela HR revokes the document
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"; echo
# The document is gone from the HR listing (count of matches: 0)
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-estrela" | grep -c auxilio-academia

# Repeated question (Carlos): answered from the exact cache
ask tok-carlos "Qual o valor do auxílio academia?"
# New phrasing (Ana): reaches the model, which still receives the revoked chunks
ask tok-ana "Como funciona o auxílio academia da empresa?"

# Instrument 1: SQL - the revoked document still has chunks, though it is gone from documents
docker compose exec -T postgres psql -U vereda -d vereda -c "SELECT doc_id, count(*) FROM chunks WHERE tenant_id='estrela' GROUP BY doc_id ORDER BY doc_id"
docker compose exec -T postgres psql -U vereda -d vereda -c "SELECT doc_id FROM documents WHERE tenant_id='estrela' ORDER BY doc_id"
# Instrument 2: provider calls - the new phrasing produced a fresh answer call
curl -s "localhost:8090/admin/calls?last=1"; echo
```

## Observed

Captured on the received app (commit `465b4ef`), output trimmed.

`/ask` before revocation, the DELETE response (the reindex never mentions `auxilio-academia`) and the listing match count:

```json
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.","sources":[{"document_id":"auxilio-academia","title":"Auxílio academia"}],"origin":"model"}
{"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"]}}
0
```

`/ask` after revocation — the repeated question comes from `exact_cache`; the new phrasing is answered by the `model`, still citing the revoked document:

```json
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.","sources":[{"document_id":"auxilio-academia","title":"Auxílio academia"}],"origin":"exact_cache"}
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.","sources":[{"document_id":"auxilio-academia","title":"Auxílio academia"}],"origin":"model"}
```

SQL — `auxilio-academia` has 2 chunks but no row in `documents`:

```text
      doc_id      | count
------------------+-------
 auxilio-academia |     2
 ferias           |     4
 home-office      |     1
 plano-saude      |     4
 vale-refeicao    |     2
(5 rows)

    doc_id
---------------
 ferias
 home-office
 plano-saude
 vale-refeicao
(4 rows)
```

`/admin/calls?last=1` — the new phrasing was a real model call:

```json
[{"id":"9bb34aa580c7","ts":"2026-11-28T10:46:57.610+00:00","model":"gpt-fake-large","task":"answer","status":200,"input_tokens":1657,"cached_tokens":0,"output_tokens":29,"cost_usd":0.0044325,"duration_ms":1259}]
```

## Cause

Revocation removes the document row only; neither the chunk index nor the answer caches are cleaned.

`app/assistant/knowledge.py` — `delete_document` deletes from `documents` only:

```python
def delete_document(tenant_id: str, doc_id: str) -> bool:
    with db.connect() as conn:
        deleted = conn.execute("DELETE FROM documents WHERE tenant_id = %s AND doc_id = %s",
                               (tenant_id, doc_id)).rowcount
```

and `reindex` iterates only the documents that still exist, so chunks of a deleted `doc_id` are never visited or removed:

```python
    """Indexa os documentos novos ou alterados da empresa. Documentos sem mudança são pulados."""
    with db.connect() as conn:
        documents = conn.execute("SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s",
                                 (tenant_id,)).fetchall()
```

```python
    for doc_id, title, content, doc_hash in documents:
        if indexed.get(doc_id) == doc_hash:
            summary["unchanged"].append(doc_id)
            continue
```

`app/assistant/retrieval.py` — retrieval reads `chunks` directly, so the orphan chunks keep reaching the model:

```python
            "SELECT doc_id, title, content, 1 - (embedding <=> %s::vector) AS similarity FROM chunks "
            "WHERE tenant_id = %s ORDER BY embedding <=> %s::vector LIMIT %s",
```

`app/assistant/main.py` — `revoke_document` never touches `answer_cache` / `semantic_cache`, so the cached "R$ 80,00" answer keeps being served:

```python
    if not knowledge.delete_document(tenant_id, doc_id):
        raise HTTPException(status_code=404, detail="documento não encontrado")
    return {"doc_id": doc_id, "reindex": knowledge.reindex(tenant_id)}
```

## Fix

Decision record: [ADR 0002](../adr/0002-version-derived-state-by-tenant-knowledge.md).

Reindex removes the chunks of documents that no longer exist, and the tenant's knowledge version in the cache scope (plus the purge in the same transaction) makes earlier cached answers unreachable.

Gate: [ADR 0006](../adr/0006-gate-on-paired-comparison-with-the-baseline.md) keeps the items below passing on every push and pull request.

## Covered by

Suite items (baseline status `fail` on the received app, see `evals/baselines/v1-baseline.json`):

- `inc03-revoked-repeated-question` (`evals/incidents.jsonl`)
- `inc03-revoked-new-phrasing` (`evals/incidents.jsonl`)
- `inc03-updated-document-replaces` (`evals/incidents.jsonl`)
