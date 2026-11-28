# Spec: F04. Truthful Answer Cache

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

**What:** Make the answer caches tell the truth and recover the provider prefix cache. (1) Every cached answer is stored and looked up under a cache scope that starts with the tenant; (2) personal questions never read or write either cache; (3) the static manual goes first in the messages and the date/time moves to a message after it.

**Why:** INC-01 (exact key = question; semantic search across tenants), INC-02 (personal answers cached by question text, stale after HR changes), INC-04 (microsecond timestamp at position 0 of the system prompt defeats prefix caching).

**Scope:**

**Included:**
- `cache.Scope` (tenant now; F05 adds the knowledge version), scoped exact key, `tenant_id` columns and filtered semantic lookup.
- Personal bypass in `main.ask`, with error handling for hr-fake failures.
- Message layout: `[system: MANUAL] [system: "Data e hora atual: <iso BRT>"] [user: TASK…]`.
- Stage spans from F03 on every path (`cache.exact_lookup`, `cache.semantic_lookup`, `cache.store`, `hr.get_employee`).
- Output contract (to F05, F06): `cache.Scope`, `cache.get_*`/`put_*` signatures, the single store call site in `main.ask`.

**Excluded:** knowledge version and invalidation (F05); output guard (F06); personal-detection rules (unchanged, out of scope); caching of "não encontrei" answers (unchanged).

[Back to Table of Contents](#table-of-contents)

## 2. Architecture Impact

```mermaid
graph TD
    Q["POST /ask"] --> P{"personal? (employee id + hr.is_personal)"}
    P -->|yes| H["hr.get_employee"] --> R["retrieval.search"] --> L["llm.chat"] --> A["answer (origin model, not cached)"]
    P -->|no| X["cache.get_exact(scope, q)"]
    X -->|hit| AX["origin exact_cache"]
    X -->|miss| EM["embed q"] --> S["cache.get_semantic(scope, v)"]
    S -->|hit| AS["origin semantic_cache"]
    S -->|miss| R2["retrieval.search"] --> L2["llm.chat"] --> ST["cache.put_exact + put_semantic (scope)"] --> AM["origin model"]
```

[Back to Table of Contents](#table-of-contents)

## 3. Technical Decisions

| Decision | Chosen Approach | Alternative Considered | Trade-off |
|---|---|---|---|
| Exact key | SHA-256 of `"<tenant>\x1f<normalized question>"` (F05 appends the version) | hash of question + separate tenant column filter | One unique key per scope; no cross-scope collision possible |
| Semantic isolation | `tenant_id` column, `WHERE tenant_id = %s` before `ORDER BY embedding <=> v LIMIT 1` | separate table per tenant | Single table, index on `tenant_id` |
| Personal answers | Never cached (no read, no write) | key by employee id + hash of HR payload | Always correct and current; costs one model call per personal question (they were wrong when cached anyway) |
| Personal detection point | Before any cache lookup; only when `X-Employee-Id` present | after lookup | Prevents serving a colleague's cached personal answer |
| hr-fake failure | 502 `{"detail": "sistema de RH indisponível"}` | answer without HR data | Never answer a personal question with someone else's or no data |
| Employee not found (404) | answer without employee block, not cached | 404 to client | Same contract shape; rare |
| Prompt layout | MANUAL static as message 1; `Data e hora atual: <ISO BRT>` as message 2 (system); user message unchanged | date inside user message | Prefix = whole manual (~1,440 tokens ≥ 1,024); 12/08 feature preserved on every call |
| Same-tenant reuse | Unchanged thresholds (0,92) inside the scope | — | R11 kept |

[Back to Table of Contents](#table-of-contents)

## 4. Component Overview

| File Path | New/Modified | Purpose | Key Responsibilities |
|---|---|---|---|
| `app/assistant/cache.py` | Modified | Caches | `Scope` dataclass (`tenant_id`; `key()`), `exact_key(scope, q)`, `get_exact/put_exact(scope, …)`, `get_semantic/put_semantic(scope, …)` |
| `app/assistant/db.py` | Modified | Schema | `tenant_id` on both cache tables; index |
| `app/assistant/main.py` | Modified | Flow | personal bypass before caches; scope construction; single store site; hr error mapping |
| `app/assistant/prompt.py` | Modified | Prompt | `system_messages()` returns static manual + date message; `build_messages` layout |
| `app/CHANGELOG.md` | Modified | History | entry for cache scope, personal policy, prompt layout |

[Back to Table of Contents](#table-of-contents)

## 5. API Contracts

No contract change. `POST /ask` keeps `{"answer", "sources", "origin"}`; new error only on personal questions when hr-fake is down:

| Code | HTTP Status | Description |
|---|---|---|
| `detail: "sistema de RH indisponível"` | 502 | hr-fake unreachable or 5xx |

[Back to Table of Contents](#table-of-contents)

## 6. Data Model

**Table: `answer_cache`**

| Column | Type | Nullable | Default | Description |
|---|---|---|---|---|
| `cache_key` | `TEXT` | No | - | PK, SHA-256 of scope + normalized question |
| `tenant_id` | `TEXT` | No | - | scope tenant |
| `question` | `TEXT` | No | - | original text |
| `response` | `JSONB` | No | - | `{answer, sources}` |
| `created_at` | `TIMESTAMPTZ` | No | `NOW()` | |

**Table: `semantic_cache`** — adds `tenant_id TEXT NOT NULL`; index `ix_semantic_cache_tenant (tenant_id)` btree.

Schema definition: `app/assistant/db.py` `SCHEMA` (`CREATE TABLE IF NOT EXISTS`). Migration command: `docker compose down -v && docker compose up -d --build --wait` (clean volume; existing tables are not altered).

[Back to Table of Contents](#table-of-contents)

## 7. Testing Strategy

Black-box through the edge and the F02 suite (no test runner in the app image).

| Test File | Test Type | Target | Coverage Goal |
|---|---|---|---|
| `evals/incidents.jsonl` | Suite | `inc01-*`, `inc02-*`, `inc04-provider-prefix-cache` | pass |
| `evals/nonregression.jsonl` | Suite | `nr-cache-same-tenant` | pass |
| `evals/golden.jsonl` | Suite | 11 items | pass |

| Scenario | Description | Assertions |
|---|---|---|
| cross-tenant exact | Bruno asks Ana's exact question | origin `model`, no Estrela value |
| hr down | `docker compose stop hr-fake`; Ana asks her balance | 502; non-personal question still 200 |
| prefix | provider reset, two model questions | second answer call `cached_tokens ≥ 1024` |

[Back to Table of Contents](#table-of-contents)

## Assumptions

- Quality gates: compile, evals unit tests, suite subset of INC-01/02/04 + `nr-cache-same-tenant` + golden, protected paths. Confidence: high.
- A second `system` message is accepted by provider-fake (it only reads the last user message for the task). Confidence: high (README: serialization covers every message).

[Back to Table of Contents](#table-of-contents)
