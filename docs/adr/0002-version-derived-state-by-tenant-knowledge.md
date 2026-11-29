# 0002. Remove orphan chunks and version cached answers by tenant knowledge

- Status: aceita
- Data: 2026-11-28
- Nível: solução

## Context

Incident: [INC-03](../incidents/INC-03.md).

After Estrela HR revoked the gym allowance document (`auxilio-academia`), the assistant kept answering "R$ 80,00 por mês". The DELETE removed only the `documents` row. Two kinds of derived state survived:

- Chunks: `reindex` iterated only the documents that still existed, so the chunks of a deleted `doc_id` were never removed and retrieval kept pasting them into the prompt (a new phrasing of the question still cited the revoked document).
- Cached answers: neither publish nor delete touched `answer_cache` / `semantic_cache`, so the repeated question was served "R$ 80,00" from `exact_cache`. The same happened when a document was updated (`home-office` going from R$ 150,00 to R$ 200,00).

## Options considered

1. Delete the chunks of the revoked document and delete cached answers whose `sources` cite it: misses answers that did not cite the document but would change with it (a new document can make a cached "not found" answer wrong), and depends on parsing cached JSON.
2. Give cached answers a short TTL: still serves revoked content until expiry, and loses reuse for no reason when nothing changed.
3. Make reindex remove chunks of every `doc_id` no longer in `documents`, and add the tenant's knowledge version to the cache scope, so any change to the tenant's documents makes all its earlier cached answers unreachable by construction; purge the rows of other versions in the same transaction.

## Decision

Option 3, in `app/assistant/knowledge.py` and `app/assistant/cache.py`:

- `knowledge.version(tenant_id)` is SHA-256 over the sorted `doc_id:content_hash` lines of the tenant's documents. Republishing identical content keeps the version (and the cached answers); any other publish or delete changes it.
- The version is part of `cache.Scope` (see [ADR 0001](0001-scope-answer-cache-by-tenant-and-skip-personal-answers.md)): the exact key includes it and both lookups filter `knowledge_version = %s`.
- `knowledge._apply` writes the new chunks, deletes `chunks` whose `doc_id` is not in `documents` (returned as `reindex.removed`), and calls `cache.purge_stale`, which deletes the tenant's cached rows of any other version. Publish embeds first and then writes document, chunks and purge in one transaction: an embedding failure returns 502 `falha ao indexar o documento` and nothing changes. Delete removes document, chunks and stale cached answers in one transaction.

## Consequences

- Better: a revoked or updated document stops influencing answers immediately, for repeated questions and new phrasings alike; correctness does not depend on the purge (the version alone makes stale rows unreachable).
- Worse: any document change empties the tenant's cache, including answers unrelated to the changed document; the first questions after a publish pay a model call again.
- To watch: the version is recomputed per `/ask` with one indexed query on `documents`; the schema change (`knowledge_version` columns) requires recreating the volume.

## Evidence

On a clean stack:

```bash
python3 evals/run.py --only inc03-revoked-repeated-question,inc03-revoked-new-phrasing,inc03-updated-document-replaces
```

Expected: three `PASS` lines and `summary: pass=3 fail=0 error=0` (each item restores the document it changed in its cleanup).

Manual replay through the edge (restore with `docker compose down -v` and a new bring-up afterwards):

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana "Qual o valor do auxílio academia?"          # "R$ 80,00", source auxilio-academia
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"; echo
#   -> {"doc_id":"auxilio-academia","reindex":{..., "removed":["auxilio-academia"]}}
ask tok-carlos "Qual o valor do auxílio academia?"       # no "R$ 80,00", no source auxilio-academia, origin "model"
docker compose exec -T postgres psql -U vereda -d vereda -At -c "SELECT count(*) FROM chunks WHERE doc_id='auxilio-academia'"
#   -> 0
```
