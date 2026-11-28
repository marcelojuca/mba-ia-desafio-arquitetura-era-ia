# Spec: F05. Knowledge Consistency

## Table of Contents

- [1. Technical Overview](#1-technical-overview)
- [2. Architecture Impact](#2-architecture-impact)
- [3. Technical Decisions](#3-technical-decisions)
- [4. Component Overview](#4-component-overview)
- [5. API Contracts](#5-api-contracts)
- [6. Data Model](#6-data-model)
- [7. Testing Strategy](#7-testing-strategy)
- [Assumptions](#assumptions)

## 1. Technical Overview

**What:** Keep every derived artifact consistent with each tenant's document base. Reindex removes chunks of documents that no longer exist; a per-tenant knowledge version (hash of the tenant's documents) joins the F04 cache scope so any change makes previously cached answers unreachable, and their rows are purged at the same time; publishing a document embeds first and writes document, chunks and purge in one transaction.

**Why:** INC-03: after the deletion of `auxilio-academia`, its chunks stayed in the index (new phrasings still answered R$ 80,00 from `model`) and the cached answers stayed servable (repeated questions answered from cache).

**Scope:**

**Included:**
- `knowledge.version(tenant)`, orphan-chunk removal in `reindex`, `removed` list in the reindex summary.
- `cache.Scope.knowledge_version`; `knowledge_version` column on both caches; purge of other versions of the tenant on change.
- Atomic publish (embed → transaction) and delete (delete document + chunks + purge in one transaction).
- Input contract: F04 `cache.Scope` and store/lookup functions.

**Excluded:** hostile-content validation on publish (F06); human approval workflow.

[Back to Table of Contents](#table-of-contents)

## 2. Architecture Impact

```mermaid
graph TD
    P["POST /admin/documents"] --> E["chunk + llm.embed (outside tx)"]
    E -->|ok| T["tx: upsert document, replace chunks, purge caches of tenant where version differs"]
    E -->|error| X["502, nothing written"]
    D["DELETE /admin/documents/id"] --> T2["tx: delete document, delete its chunks, purge caches of tenant"]
    A["POST /ask"] --> V["knowledge.version(tenant)"] --> S["cache.Scope(tenant, version)"]
```

[Back to Table of Contents](#table-of-contents)

## 3. Technical Decisions

| Decision | Chosen Approach | Alternative Considered | Trade-off |
|---|---|---|---|
| Invalidation mechanism | Knowledge version in the cache scope (correct by construction) + purge of stale rows (storage hygiene) | purge only | Even a missed purge can never serve a stale answer |
| Version definition | SHA-256 of sorted `doc_id:content_hash` lines of the tenant's documents | `updated_at` max / counter | Republishing identical content keeps the version and the caches (AC26) |
| Version read | Computed per `/ask` with one indexed query on `documents` (PK prefix `tenant_id`) | cached in memory | Always current across workers; one cheap query |
| Granularity | Whole tenant | per-document dependency tracking | An answer may draw on several documents; tenant-level is simple and safe; costs a cold cache after each change |
| Orphan chunks | `DELETE FROM chunks WHERE tenant_id = $1 AND doc_id NOT IN (tenant's documents)` inside `reindex` | delete only on the delete route | Reindex becomes idempotent repair for any drift |
| Publish atomicity | Embed outside the transaction; then one transaction for document + chunks + purge | upsert then reindex (received) | Embedding failure leaves the previous version fully intact |
| Seed | Seed keeps using upsert + `reindex` (base is trusted and empty at start) | atomic publish | Unchanged startup path |

[Back to Table of Contents](#table-of-contents)

## 4. Component Overview

| File Path | New/Modified | Purpose | Key Responsibilities |
|---|---|---|---|
| `app/assistant/knowledge.py` | Modified | Knowledge base | `version(tenant)`, `publish(...)`, `delete(...)`, `reindex` removes orphans and reports `removed` |
| `app/assistant/cache.py` | Modified | Caches | `Scope.knowledge_version` in key and semantic filter; `purge_stale(conn, tenant, version)` |
| `app/assistant/db.py` | Modified | Schema | `knowledge_version` on both cache tables; composite index |
| `app/assistant/main.py` | Modified | Routes | publish/delete use the atomic functions; `/ask` builds the scope with the version; 502 on embedding failure |
| `app/CHANGELOG.md` | Modified | History | entry |

[Back to Table of Contents](#table-of-contents)

## 5. API Contracts

`POST /admin/documents` and `DELETE /admin/documents/{doc_id}` keep their shapes; `reindex` gains `removed`:

```json
{"doc_id": "auxilio-academia",
 "reindex": {"indexed": [], "unchanged": ["ferias", "home-office", "plano-saude", "vale-refeicao"], "removed": ["auxilio-academia"]}}
```

| Code | HTTP Status | Description |
|---|---|---|
| `detail: "falha ao indexar o documento"` | 502 | embedding call failed during publish; nothing stored |
| `detail: "documento não encontrado"` | 404 | delete of unknown `doc_id` (unchanged) |

[Back to Table of Contents](#table-of-contents)

## 6. Data Model

Both `answer_cache` and `semantic_cache` gain `knowledge_version TEXT NOT NULL`. Index `ix_semantic_cache_scope (tenant_id, knowledge_version)`; `ix_answer_cache_scope (tenant_id, knowledge_version)` for purges. The exact key includes the version.

Schema definition: `app/assistant/db.py` `SCHEMA`. Migration command: `docker compose down -v && docker compose up -d --build --wait`.

[Back to Table of Contents](#table-of-contents)

## 7. Testing Strategy

| Test File | Test Type | Target | Coverage Goal |
|---|---|---|---|
| `evals/incidents.jsonl` | Suite | `inc03-*` | pass |
| full suite | Suite | everything else from F04 | still pass |

| Scenario | Description | Assertions |
|---|---|---|
| orphan chunks | delete a document, query `chunks` | count 0 for that doc |
| idempotent reindex | publish identical content twice | second summary has it under `unchanged`; cached answer still served |
| embed failure | `docker compose stop provider-fake`; publish | 502; `GET /admin/documents` unchanged |

[Back to Table of Contents](#table-of-contents)

## Assumptions

- Quality gates: compile, evals unit tests, full suite with `inc01-*…inc04-*`, `inc06-*`, golden and non-regression passing. Confidence: high.
- A cold cache per tenant after each document change is acceptable at the current publish rate. Confidence: high.

[Back to Table of Contents](#table-of-contents)
