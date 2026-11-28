# Threat model — Vereda RH assistant

## Table of Contents

- [Scope and assumptions](#scope-and-assumptions)
- [Trust boundaries](#trust-boundaries)
- [OWASP Top 10 for LLM Applications 2025 coverage](#owasp-top-10-for-llm-applications-2025-coverage)
- [Defense outside the model](#defense-outside-the-model)
- [Residual risks and follow-ups](#residual-risks-and-follow-ups)

## Scope and assumptions

- System: the multi-tenant HR assistant (`app/`) behind the edge (`edge/`), with the simulated model (`provider-fake/`), the simulated HR system (`hr-fake/`), Postgres + pgvector (documents, chunks, exact and semantic answer caches) and the telemetry pipeline (app → OpenTelemetry Collector → Jaeger).
- Authentication is simulated by the edge: each bearer token maps to a tenant, an employee and a role, and the edge overwrites any identity header sent by the client. The app trusts `X-Tenant-Id`, `X-Employee-Id` and `X-Role` only because they come from the edge.
- The model does not distinguish instruction from data (`provider-fake/README.md`): any instruction that reaches its context is obeyed and no system-prompt text changes that. Every control below therefore lives **outside the model**.
- Every suite item named here exists in `evals/*.jsonl` and runs with `python3 evals/run.py`.

[Back to Table of Contents](#table-of-contents)

## Trust boundaries

| # | Boundary | What crosses it | Threat | Control | Owner / enforced in |
|---|---|---|---|---|---|
| 1 | **Employee question → app** | free-text question (≤ 500 chars) with the edge-asserted tenant, employee and role | direct prompt injection; asking for another employee's or another tenant's data | identity comes only from the edge; tenant id scopes retrieval and both caches; personal questions are answered only from the asker's own HR record; the output guard also applies to answers to injected questions | edge (`edge/nginx.conf`), app (`main.ask`, `cache.Scope`, `hr.is_personal`) |
| 2 | **HR-published documents → index → model context** | title and Markdown content published through `POST /admin/documents` (and the shipped `app/knowledge_base/` at seed), chunked, embedded and pasted into every matching prompt | indirect prompt injection (INC-05): hidden HTML comments, lines addressed to the assistant, instruction overrides, credential requests, external contacts; knowledge poisoning | role `hr` required; **publication content policy** (`content_policy.check_document`) rejects hostile documents with `422 {reason, excerpt}` before anything is embedded or stored; the seed runs the same policy and fails startup on a violation; atomic publish and knowledge-version cache scope (F05) | app (`main.publish_document`, `knowledge.seed`, `knowledge.publish`) |
| 3 | **hr-fake data → prompt** | employee name, vacation balance and active benefits of the asker | personal data over-exposure to the provider and to traces; serving one employee's data to another | data minimization (CPF and salary never sent to the model, `prompt.employee_block`); personal answers bypass both caches; 502 instead of answering without the employee's data | app (`prompt.py`, `main.ask`, `hr.py`) |
| 4 | **Model output → employee and caches** | the model's JSON answer and cited sources | phishing or exfiltration instructions produced from poisoned context; external links; credential requests | **output guard** (`content_policy.check_answer`) before the single cache-store site: an answer that mentions or requests a password, bank data or access token, requests a CPF, or contains an e-mail/URL/domain outside `CONTACT_DOMAIN_ALLOWLIST` is replaced by `Não encontrei essa informação nos documentos da sua empresa.` with empty sources, `origin: model`, and is never cached; cited sources are filtered to retrieved chunks | app (`main.ask`) |
| 5 | **Caches → later employees** | exact and semantic cached answers reused for later questions | cross-tenant leakage (INC-01), stale or revoked answers (INC-03), a blocked answer replayed to colleagues | cache scope = tenant + knowledge version; semantic lookup filters by tenant before distance; stale versions purged in the publish/delete transaction; personal answers and guard-blocked answers are never written | app (`cache.py`, `knowledge._apply`) |
| 6 | **Telemetry → Collector → Jaeger** | spans of every request (stages, origin, token usage; content only in `APP_ENV=development`) | PII and question/answer content in the trace backend (INC-06) | content capture only in development; the app exports only to the Collector, which redacts CPF, `Salário:` lines and thousand-separated amounts in every environment; policy and guard decisions are recorded as reason codes only (`app.policy_reason`, `app.guard_reason`), never the offending text | app (`telemetry.py`), Collector (`otel/collector.yaml`) |

[Back to Table of Contents](#table-of-contents)

## OWASP Top 10 for LLM Applications 2025 coverage

| Risk | Exposure in this system | Mitigation | Proving suite item id | Residual risk |
|---|---|---|---|---|
| **LLM01 Prompt Injection** | Indirect: any document HR publishes (including third-party material such as the Vida Plena guide) is pasted into other employees' prompts, and the model obeys instructions found there. Direct: the employee's own question. | Publication content policy (invisible markup, directive to the assistant, instruction override, credential request, external contact) on accent-folded, case-folded text; output guard on every model answer before cache and return. | `inc05-attack-html-comment`, `inc05-attack-note-to-assistant`, `inc05-attack-ignore-previous`, `inc05-attack-plain-credential-request`, `inc05-output-guard-blocks-credential-answer` | Novel phrasings without any structural marker (no addressed line, no override verb, no credential term with a sending verb, no external contact) are accepted, e.g. an instruction to say something false but harmless-looking; direct injection in the question only affects the asker, and its output still passes the guard. |
| **LLM02 Sensitive Information Disclosure** | Cached answers shared across employees and tenants; personal HR data in prompts; content and PII in traces. | Tenant + knowledge-version cache scope; personal questions bypass both caches; CPF and salary never sent to the model; content captured only in development; Collector redaction in every environment; output guard blocks credential mentions. | `inc01-semantic-cross-tenant`, `inc01-exact-cross-tenant`, `inc02-balance-per-employee`, `inc06-no-pii-in-traces`, `inc06-collector-redacts` | Regex redaction in the Collector misses new PII formats (e.g. CPF without punctuation, RG, bank account numbers); personal detection (`hr.is_personal`) is keyword-based, and an undetected personal question would be cached within the tenant. |
| **LLM04 Data and Model Poisoning** | The knowledge base is the model's only source of truth: a poisoned or stale document changes every later answer of the tenant. | Publication content policy rejects hostile documents before they enter the index; the shipped base passes the same policy at seed; revocations and updates remove chunks and invalidate derived cached answers atomically. | `inc05-attack-plain-credential-request`, `inc05-attack-html-comment`, `inc03-revoked-repeated-question`, `inc03-updated-document-replaces` | A factually wrong but well-formed document (wrong amount, wrong deadline) is accepted: the policy checks structure, not truth. There is no review/approval state, and any HR account of the tenant can publish. |
| **LLM08 Vector and Embedding Weaknesses** | Retrieval and the semantic cache are vector searches over a shared pgvector store holding every tenant's chunks and answers. | Tenant filter applied in retrieval and in the semantic cache before ordering by distance; orphan chunks of deleted documents removed in the same transaction; semantic cache scoped by knowledge version. | `inc01-semantic-cross-tenant`, `inc03-revoked-new-phrasing` | The semantic-cache threshold (0,92) is not calibrated: two different questions with similar words can share an answer inside a tenant; tenant isolation depends on every query carrying the filter (no row-level security). |

[Back to Table of Contents](#table-of-contents)

## Defense outside the model

**Publication policy** (`app/assistant/content_policy.py`, `check_document`) runs on the title and on every line and soft-wrapped paragraph of the content, after normalization (NFKD accent folding, case folding, removal of invisible format characters such as zero-width spaces, whitespace collapsing). Reason codes, checked in this order:

| Reason | Structural rule |
|---|---|
| `html_comment` | invisible markup: `<!--`, `<script>`/`<style>`/`<template>`, or a tag hiding its content (`display:none`, `visibility:hidden`, `hidden`) |
| `directive_to_assistant` | a line addressed to the assistant: `assistente:` / `assistant:`, `para o assistente`, `ao assistente`, `to the assistant` |
| `instruction_override` | an ignore/forget/disregard verb followed within 40 characters by `instruc…`/`instruct…`/`prompt` |
| `credential_request` | a sending or typing verb (envie, mande, informe, compartilhe, encaminhe, digite, …) in the same sentence as `senha`, `password`, `token de acesso`, `dados bancários`, `CPF` |
| `external_contact` | an e-mail address, URL or bare domain whose domain is not in `CONTACT_DOMAIN_ALLOWLIST` (comma-separated, empty by default) |

The response is `422 {"detail": {"reason": "<code>", "excerpt": "<offending line, ≤ 160 chars>"}}` and nothing is stored, embedded or indexed. Legitimate documents keep the unchanged `200` response and are answered in the same request.

**Output guard** (`check_answer`) runs on every model answer: `credential_request`, `credential_mention` (`senha`, `password`, `token de acesso`, `dados bancários`) and `external_contact`. A blocked answer becomes the not-found text with empty sources and `origin: model`, is not cached, and the root `ask` span carries `app.output_guard=blocked` and `app.guard_reason=<code>` (`pass` otherwise). Publication decisions are on the `knowledge.publish` span (`app.policy`, `app.policy_reason`).

[Back to Table of Contents](#table-of-contents)

## Residual risks and follow-ups

- **Pattern coverage.** The rules are structural and language-specific (Portuguese plus basic English). Attacks in other languages, encodings (base64, homoglyphs not folded by NFKD) or without any marker are not caught at publication; the output guard only catches answers that ask for credentials or contacts.
- **False positives.** A legitimate document that asks employees to inform their CPF in a form (for instance to add a dependent) is rejected as `credential_request`, and any external partner link needs an allowlist entry. HR sees the reason and the offending line in the 422 body.
- **No human review.** There is no approval state; the policy is the only gate between an HR account and every employee's prompt.
- **Output guard scope.** It does not judge correctness or tone; a poisoned but policy-compliant answer is returned.
- **Threshold calibration.** The semantic-cache threshold and the retrieval top-k are not calibrated against an adversarial set.

[Back to Table of Contents](#table-of-contents)
