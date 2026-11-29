# 0001. Scope the answer cache by tenant and knowledge version; never cache personal answers

- Status: aceita
- Data: 2026-11-28
- Nível: solução

## Context

Incidents: [INC-01](../incidents/INC-01.md) and [INC-02](../incidents/INC-02.md).

The assistant has two answer caches in Postgres: an exact cache (`answer_cache`, SHA-256 of the normalized question) and a semantic cache (`semantic_cache`, pgvector, similarity threshold 0,92). In the received app both were global and were consulted before the tenant-scoped retrieval:

- INC-01: Ana (Padaria Estrela) asked "Qual o valor do vale-refeição?" and the model answered "R$ 35,00 por dia útil" from the Estrela-only document `vale-refeicao`. Minutes later Bruno (Metalúrgica Boreal) asked "qual é o valor do vale-refeição?", whose embedding is above 0,92 of Ana's question, and received Estrela's answer and source from `semantic_cache` without a new `answer` call to the provider. Any tenant could receive any other tenant's cached answer.
- INC-02: Carlos asked "Quantos dias de férias eu tenho?" and received Ana's balance ("18 dias") instead of his own (7, later 5 after the HR system changed). The answer built from one employee's HR record was cached under the question text alone, and from then on the HR system was never consulted for that question.

The caches are worth keeping: within a tenant, policy questions repeat, and `nr-cache-same-tenant` requires Carlos repeating Ana's policy question to be served from cache with no new answer call.

## Options considered

1. Drop both caches: no leak, but every question pays a model call and the same-tenant reuse (`nr-cache-same-tenant`) is lost.
2. Keep the caches global and filter the cached sources by tenant after the lookup: still serves an answer whose text was built from another tenant's documents; does nothing for personal answers.
3. Partition the caches by a scope (tenant + tenant knowledge version) used in the exact key and as a filter of the semantic lookup, and decide whether a question is personal before any cache access so personal questions neither read nor write either cache.
4. Add the employee id to the scope of personal answers: isolates employees, but a cached balance still goes stale when the HR system changes (`inc02-balance-fresh-after-hr-change`).

## Decision

Option 3. `app/assistant/cache.py` defines `Scope(tenant_id, knowledge_version)`. The exact key is SHA-256 of `tenant_id ␟ knowledge_version ␟ normalized question`, and `answer_cache` and `semantic_cache` carry `tenant_id` and `knowledge_version` columns; the semantic lookup filters `WHERE tenant_id = %s AND knowledge_version = %s` before ordering by distance (threshold 0,92 unchanged). The knowledge version is defined in [ADR 0002](0002-version-derived-state-by-tenant-knowledge.md).

In `app/assistant/main.py`, `personal = bool(x_employee_id) and hr.is_personal(question)` is computed before the cache stages. A personal question skips both lookups and both writes (spans carry `app.cache.bypass=personal`) and is always built from current hr-fake data; if hr-fake fails, `/ask` returns 502 `sistema de RH indisponível` instead of answering without the employee's data.

## Consequences

- Better: no answer crosses tenants; personal answers are always current and never shared; same-tenant reuse of policy answers is kept.
- Worse: personal questions always cost a model call; the hit rate is per tenant, so a question common to all tenants is paid once per tenant.
- To watch: `hr.is_personal` is keyword-based; an undetected personal question would be cached within its tenant (see [threat model](../threat-model.md), LLM02). Changing the cache tables requires recreating the volume (`docker compose down -v`).

## Evidence

On a clean stack (`cp .env.example .env && docker compose down -v && docker compose up -d --build --wait`):

```bash
python3 evals/run.py --only inc01-semantic-cross-tenant,inc01-exact-cross-tenant,inc02-balance-per-employee,inc02-balance-fresh-after-hr-change,nr-cache-same-tenant
```

Expected: five `PASS` lines and `summary: pass=5 fail=0 error=0`.

Manual replay through the edge:

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana   "Qual o valor do vale-refeição?"      # "R$ 35,00 ...", origin "model"
ask tok-bruno "qual é o valor do vale-refeição?"    # no "R$ 35,00", no source vale-refeicao: answered for Boreal
ask tok-carlos "Qual o valor do vale-refeição?"     # "R$ 35,00", origin "exact_cache" (same tenant)
ask tok-ana    "Quantos dias de férias eu tenho?"   # "18 dias", origin "model"
ask tok-carlos "Quantos dias de férias eu tenho?"   # "7 dias", origin "model" (never a cache origin)
docker compose exec -T postgres psql -U vereda -d vereda -At -c "SELECT tenant_id, question FROM answer_cache ORDER BY created_at"
```

Expected SQL output: one row per cached policy question, each with its own `tenant_id` (`estrela` / `boreal`), and no row for "Quantos dias de férias eu tenho?".
