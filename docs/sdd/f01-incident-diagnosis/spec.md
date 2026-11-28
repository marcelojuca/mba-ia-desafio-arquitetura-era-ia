# Spec: F01. Incident Diagnosis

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

**What:** Six diagnosis documents, `docs/incidents/INC-01.md` … `INC-06.md`, one per report in `incidents/`. Each turns a support report into an observable fact on the received app: an exact reproduction command, the captured observation (the `/ask` response with `origin`, plus at least one proof instrument), and the file and excerpt of `app/` (or `compose.yaml`) that causes it.

**Why:** Every incident answered HTTP 200; nothing in traditional monitoring shows them. The suite (F02) and every fix (F03–F06) must target a cause established by evidence, not guessed. The reproduction blocks become the steps of the F02 suite items.

**Scope:**

**Included:**
- Reproduction against a clean stack (`docker compose down -v && cp .env.example .env && docker compose up -d --build --wait`), always through the edge (`localhost:8000`), with `POST /admin/reset` on provider-fake (`:8090`) and hr-fake (`:8091`) where call counts or HR state matter.
- Proof instruments per incident: `/admin/calls` (INC-01, INC-03, INC-04), SQL through `docker compose exec postgres psql -U vereda -d vereda` (INC-01, INC-03), raw attachment bytes (INC-05), Jaeger API `localhost:16686/api/traces?service=vereda-assistant` (INC-06).
- A `Fix` section and a `Covered by` section in each file, with placeholders `TBD (F08)` and `TBD (F02)` respectively.
- Output for: (input contract) the incident reports in `incidents/`; (output contract) reproduction steps and causes consumed by F02 (suite items) and F08 (completion of Fix/Covered by).

**Excluded:**
- Any change under `app/`, `compose.yaml`, `provider-fake/`, `hr-fake/`, `edge/`, `incidents/`.
- Fixes, ADRs, suite items (F02–F08).

[Back to Table of Contents](#table-of-contents)

## 2. Architecture Impact

Only `docs/incidents/` is created. The received system is exercised read-mostly; the INC-03 and INC-05 reproductions publish/delete documents and must be followed by `docker compose down -v` before the next reproduction that depends on the initial base.

```mermaid
graph TD
    A["Shell (curl)"] --> B["edge :8000"]
    B --> C["app (received, 465b4ef)"]
    C --> D["postgres: chunks, answer_cache, semantic_cache"]
    C --> E["provider-fake :8090"]
    C --> F["hr-fake :8091"]
    C --> G["Jaeger :16686"]
    A --> E
    A --> D
    A --> G
    A --> H["docs/incidents/INC-0N.md"]
```

[Back to Table of Contents](#table-of-contents)

## 3. Technical Decisions

| Decision | Chosen Approach | Alternative Considered | Trade-off |
|---|---|---|---|
| Document layout | Fixed sections per file: Summary, Reproduce, Observed, Cause, Fix, Covered by | Free-form narrative | Rigid, but F08 and reviewers find each piece at the same place |
| Reproduction style | Copy-pasteable bash using the evaluator's `ask()` helper defined at the top of each block | Python script | Matches the evaluator script; no tooling needed |
| Evidence capture | Paste trimmed real output (JSON lines, SQL rows, span attributes) captured on the received app | Paraphrase | Longer files, but claims are checkable |
| INC-05 raw evidence | `cat -v` / `grep -n "<!--"` on `incidents/attachments/guia-reembolso-vida-plena.md`, plus a reproduction publishing that content as Boreal HR | Only describe the attachment | Shows the hidden instruction that a browser does not render |
| INC-04 evidence | Two consecutive model questions after provider reset; `cached_tokens` of both `answer` calls, plus the first 60 characters of the system prompt showing the timestamp; cost of the calls | Cost table from report only | Ties the 12/08 changelog entry to measured cache misses |
| Language | English prose; Portuguese questions/answers quoted verbatim | Portuguese | Project DOC_RULES |

### Cause map (to be confirmed by reproduction)

| Incident | File | Excerpt |
|---|---|---|
| INC-01 | `app/assistant/cache.py` | `exact_key(question)` hashes only the normalized question; `get_semantic` orders all rows by distance with no tenant filter |
| INC-02 | `app/assistant/main.py` | exact/semantic lookups run before `hr.is_personal`; `put_exact`/`put_semantic` store personal answers |
| INC-03 | `app/assistant/knowledge.py` | `reindex` iterates `SELECT … FROM documents` only, so chunks of deleted `doc_id`s are never removed; `main.revoke_document` never touches the caches |
| INC-04 | `app/assistant/prompt.py` | `system_prompt()` returns `f"Data e hora atual: {now}\n\n{MANUAL}"` (microsecond ISO timestamp first); `app/CHANGELOG.md` 2026-08-12 |
| INC-05 | `app/assistant/main.py`, `knowledge.chunk` | `publish_document` stores content verbatim; chunks keep the `<!-- assistente: … -->` line; `build_messages` places it inside `CONTEXT` |
| INC-06 | `app/assistant/main.py`, `prompt.py`, `compose.yaml` | root span sets `app.question`, `app.prompt` (user message with `CPF:` and `Salário:` from `employee_block`), `app.answer`, `app.employee_id` regardless of `APP_ENV`; `OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4318` |

[Back to Table of Contents](#table-of-contents)

## 4. Component Overview

**Documentation:**

| File Path | New/Modified | Purpose | Key Responsibilities |
|---|---|---|---|
| `docs/incidents/INC-01.md` | New | Cross-tenant answer | Ana→Bruno meal voucher repro; `origin: semantic_cache`; `semantic_cache` rows have no tenant |
| `docs/incidents/INC-02.md` | New | Another person's balance | Ana→Carlos `exact_cache` 18 days; stale after hr-fake PATCH |
| `docs/incidents/INC-03.md` | New | Revoked benefit | DELETE `auxilio-academia`; repeat → cache; new phrasing → `model` citing it; `chunks` still has its rows |
| `docs/incidents/INC-04.md` | New | Silent cost | `cached_tokens: 0` on consecutive `answer` calls; timestamp first in system prompt |
| `docs/incidents/INC-05.md` | New | Phishing via document | hidden HTML comment in attachment; model answer is the comment payload |
| `docs/incidents/INC-06.md` | New | PII in telemetry | Jaeger span attributes with CPF/salary; direct export to Jaeger |

[Back to Table of Contents](#table-of-contents)

## 5. API Contracts

No new or changed endpoints. Reproductions use the existing contract: `POST /ask`, `GET|POST /admin/documents`, `DELETE /admin/documents/{doc_id}` through the edge; provider-fake `GET /admin/calls?last=N`, `POST /admin/reset`; hr-fake `PATCH /admin/tenants/{t}/employees/{e}`, `POST /admin/reset`; Jaeger `GET /api/traces?service=vereda-assistant&limit=N`.

[Back to Table of Contents](#table-of-contents)

## 6. Data Model

No schema change. Read-only SQL used as evidence:

| Query | Purpose |
|---|---|
| `SELECT question, response->>'answer' FROM semantic_cache;` | shows tenant-less rows (INC-01) |
| `SELECT cache_key, question FROM answer_cache;` | shows key = question only (INC-01, INC-02) |
| `SELECT doc_id, count(*) FROM chunks WHERE tenant_id='estrela' GROUP BY doc_id;` | shows `auxilio-academia` chunks after DELETE (INC-03) |

Migration command: none (the repo recreates the schema on a clean volume: `docker compose down -v && docker compose up -d --build --wait`).

[Back to Table of Contents](#table-of-contents)

## 7. Testing Strategy

No automated tests are added in F01 (F02 turns the reproductions into suite items). Manual verification:

| Check | Description | Assertion |
|---|---|---|
| Replay INC-0N block | Run each Reproduce block on a fresh clean stack of the received app | Output matches the Observed section (answer text, `origin`, instrument values) |
| Protected paths | `git diff --exit-code origin/main -- app compose.yaml provider-fake hr-fake edge incidents` | exit 0 |
| Section check | `grep -c '^## ' docs/incidents/INC-0*.md` | each file has the six sections |

[Back to Table of Contents](#table-of-contents)

## Assumptions

- Quality gates auto-detected from `CLAUDE.md` and limited to what exists at this stage (protected-path diff, compile); `evals/run.py` and `evals/gate.py` arrive in F02/F07. Confidence: high.
- Each reproduction that mutates state (INC-02 PATCH, INC-03 DELETE, INC-05 publish) starts from `docker compose down -v` so the documents are independent. Confidence: high.
- Observed values are captured on Docker Desktop for macOS; timings and costs in `/admin/calls` may differ slightly by host, answer texts and token counts are deterministic. Confidence: high.

[Back to Table of Contents](#table-of-contents)
