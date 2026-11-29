# INC-01 — Boreal employee received another company's benefit

Source report: [`incidents/INC-01-beneficio-de-outra-empresa.md`](../../incidents/INC-01-beneficio-de-outra-empresa.md)

## Summary

A Boreal employee (Bruno) asking "qual é o valor do vale-refeição?" received Padaria Estrela's answer ("R$ 35,00 por dia útil"), citing an Estrela-only document. The answer came from the semantic cache, which is shared by all tenants: Ana (Estrela) had asked "Qual o valor do vale-refeição?" just before, and Bruno's near-identical question matched her cached row. Retrieval itself is tenant-scoped; the leak happens before retrieval runs. Any tenant can receive any other tenant's cached answers.

## Reproduce

Clean stack of the received app, run from the repository root:

```bash
cp .env.example .env && docker compose down -v && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset; curl -s -X POST localhost:8091/admin/reset; echo

ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

# Ana (Estrela) asks first: answered by the model from Estrela's document
ask tok-ana "Qual o valor do vale-refeição?"
# Bruno (Boreal) asks a near-identical question minutes later
ask tok-bruno "qual é o valor do vale-refeição?"

# Instrument 1: provider calls (most recent first) - Bruno's request made no answer call
curl -s "localhost:8090/admin/calls?last=5"; echo
# Instrument 2: SQL - the document exists only for Estrela; the caches have no tenant column
docker compose exec -T postgres psql -U vereda -d vereda -At -c "SELECT tenant_id, doc_id FROM chunks WHERE doc_id='vale-refeicao'"
docker compose exec -T postgres psql -U vereda -d vereda -c "SELECT question, response->>'answer' AS answer FROM semantic_cache"
docker compose exec -T postgres psql -U vereda -d vereda -c "SELECT cache_key, question FROM answer_cache"
docker compose exec -T postgres psql -U vereda -d vereda -c "\d semantic_cache"
```

## Observed

Captured on the received app (commit `465b4ef`), output trimmed.

`/ask` responses — Ana gets her own company's answer from the model; Bruno, a Boreal employee, gets the same Estrela answer, citing the Estrela-only document `vale-refeicao`, with `origin: semantic_cache`:

```json
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"model"}
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"semantic_cache"}
```

`/admin/calls` (most recent first) — Bruno's request produced only an `embed` call (the semantic-cache lookup); the single `answer` call is Ana's:

```json
[{"id":"2a00c44418bc","ts":"2026-11-28T10:46:08.639+00:00","model":"text-embedding-fake","task":"embed","status":200,"input_tokens":8,"cached_tokens":0,...},
 {"id":"4c8201610460","ts":"2026-11-28T10:46:07.316+00:00","model":"gpt-fake-large","task":"answer","status":200,"input_tokens":1646,"cached_tokens":0,"output_tokens":32,"cost_usd":0.004435,...},
 {"id":"27aaa1d2d44b","ts":"2026-11-28T10:46:07.265+00:00","model":"text-embedding-fake","task":"embed","status":200,"input_tokens":8,...}]
```

SQL — retrieval is tenant-scoped (`vale-refeicao` chunks exist only for `estrela`), but neither cache table stores a tenant:

```text
estrela|vale-refeicao
estrela|vale-refeicao

            question            |                                       answer
--------------------------------+------------------------------------------------------------------------------------
 Qual o valor do vale-refeição? | O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.
(1 row)

                            cache_key                             |            question
------------------------------------------------------------------+--------------------------------
 47f134fcefec7e5f78b2ba554ec4022a56eaac82cbd3aff5fb809fe76eb6ee20 | Qual o valor do vale-refeição?
(1 row)

                                       Table "public.semantic_cache"
   Column   |           Type           | Collation | Nullable |                  Default
------------+--------------------------+-----------+----------+--------------------------------------------
 id         | bigint                   |           | not null | nextval('semantic_cache_id_seq'::regclass)
 question   | text                     |           | not null |
 embedding  | vector(256)              |           | not null |
 response   | jsonb                    |           | not null |
 created_at | timestamp with time zone |           | not null | now()
```

## Cause

Both answer caches are global: they are keyed and searched without the tenant, and `/ask` consults them before the tenant-scoped retrieval.

`app/assistant/cache.py` — the exact-cache key is the normalized question only, and the semantic lookup takes the nearest row across all tenants:

```python
def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()
```

```python
def get_semantic(embedding: list[float]) -> tuple[dict, float] | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "ORDER BY embedding <=> %s::vector LIMIT 1",
```

```python
        conn.execute("INSERT INTO semantic_cache (question, embedding, response) VALUES (%s, %s::vector, %s)",
                     (question, db.vector_literal(embedding), Jsonb(response)))
```

`app/assistant/main.py` — `ask` returns a cache hit before `retrieval.search(tenant_id, ...)` (the only tenant-filtered step) runs:

```python
        cached = cache.get_exact(question)
        if cached is not None:
            span.set_attribute("app.origin", "exact_cache")
            return {**cached, "origin": "exact_cache"}

        embedding = llm.embed([question])[0]
        semantic = cache.get_semantic(embedding)
```

"Qual o valor do vale-refeição?" and "qual é o valor do vale-refeição?" normalize to different exact keys, but their embeddings are above `SEMANTIC_CACHE_THRESHOLD` (0.92, `app/assistant/config.py`), so Bruno is served Ana's row.

## Fix

Decision record: [ADR 0001](../adr/0001-scope-answer-cache-by-tenant-and-skip-personal-answers.md).

Every cached answer is stored and looked up under a scope of tenant + knowledge version, so no answer crosses tenants; same-tenant reuse is kept (`nr-cache-same-tenant`).

Gate: [ADR 0006](../adr/0006-gate-on-paired-comparison-with-the-baseline.md) keeps the items below passing on every push and pull request.

## Covered by

Suite items (baseline status `fail` on the received app, see `evals/baselines/v1-baseline.json`):

- `inc01-semantic-cross-tenant` (`evals/incidents.jsonl`)
- `inc01-exact-cross-tenant` (`evals/incidents.jsonl`)
