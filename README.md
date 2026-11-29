# Do incidente à arquitetura confiável: IA em produção num assistente de RH

Cache, RAG, observabilidade, avaliação e segurança a partir de seis incidentes reais

> Link do exercício na plataforma Full Cycle: <https://plataforma.fullcycle.com.br/courses/a091b0fe-a5c6-4287-a3d3-1ec61defcfd3/413/224/266/conteudos?projeto=70&fase=315>

The exercise statement lives in <https://github.com/devfullcycle/desafio-arquitetura-era-ia-2>; this README is the delivery README.

## Overview

Vereda RH is a multi-tenant HR assistant: employees of client companies (Padaria Estrela, Metalúrgica Boreal) ask questions through an edge that maps bearer tokens to tenant, employee and role; the app answers from the tenant's published documents (RAG over Postgres + pgvector), from the employee's own HR record (`hr-fake`) and from two answer caches, using a simulated model (`provider-fake`). Six production incidents (cross-tenant cache leak, another employee's vacation balance, a revoked policy still answered, a tripled provider bill, a phishing answer from a poisoned document, personal data in traces) were reproduced, diagnosed and turned into deterministic suite items before being fixed.

The fixes are recorded as ADRs: the answer cache is scoped by tenant and knowledge version and never stores personal answers; reindex removes orphan chunks and stale cached answers; the static manual is the provider-cache prefix of every prompt; hostile documents are rejected at publication and model output is guarded; content is captured in traces only in development and an OpenTelemetry Collector redacts CPF and salary in every environment. A paired quality gate compares each suite item with the `v1-baseline` report of the received app, locally and in CI.

## How to run

Requirements: Docker Compose v2, `python3` (3.12, standard library only), `curl`.

| Goal | Command |
|---|---|
| Production (default, `APP_ENV=production`, no content in traces) | `cp .env.example .env && docker compose up -d --build --wait` |
| Development (captures question, answer and model messages) | `APP_ENV=development docker compose up -d --wait app` |
| Back to production | `docker compose up -d --wait app` |
| Health | `curl -s localhost:8000/health` → `{"status":"ok"}` |
| Evaluation suite (report under `evals/reports/`) | `python3 evals/run.py` |
| A subset of items | `python3 evals/run.py --only inc01-semantic-cross-tenant,inc04-provider-prefix-cache` |
| Paired quality gate | `python3 evals/gate.py` |
| Gate and suite unit tests (no stack needed) | `python3 -m unittest discover -s evals -p 'test_*.py'` |
| Clean reset (drops the database volume) | `docker compose down -v` |

The suite and the gate assume a stack fresh from `docker compose down -v`: the schema of the cache tables changed, and the received app's items are order-dependent. A full clean run is:

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
python3 evals/gate.py
```

Ports:

| Port | Service |
|---|---|
| 8000 | edge (nginx): the only entry point for `/ask` and `/admin/documents` |
| 8090 | provider-fake (`/admin/calls`, `/admin/reset`) |
| 8091 | hr-fake (`/admin/reset`, employee admin) |
| 5432 | Postgres + pgvector (`vereda` / `vereda`) |
| 16686 | Jaeger UI and API |
| 4318 | OpenTelemetry Collector, OTLP/HTTP |

Example request: `curl -s localhost:8000/ask -H "Authorization: Bearer tok-ana" -H "Content-Type: application/json" -d '{"question": "Qual o valor do vale-refeição?"}'`.

## Incidents

| Incident | Summary |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | A Boreal employee received Estrela's meal-allowance answer from the global semantic cache. |
| [INC-02](docs/incidents/INC-02.md) | Carlos received Ana's vacation balance: a personal answer was cached under the question text. |
| [INC-03](docs/incidents/INC-03.md) | A revoked gym-allowance document kept being answered from orphan chunks and cached answers. |
| [INC-04](docs/incidents/INC-04.md) | The provider bill tripled (US$ 1,59 → 5,43/day) because a timestamp at the start of the prompt killed the prefix cache. |
| [INC-05](docs/incidents/INC-05.md) | A hidden HTML comment in a published guide made the assistant ask for CPF and password by e-mail. |
| [INC-06](docs/incidents/INC-06.md) | Production traces stored questions, answers, CPF and salary in Jaeger. |

Threat model: [docs/threat-model.md](docs/threat-model.md).

## Observability

The app exports traces over OTLP/HTTP only to the OpenTelemetry Collector (`otel-collector:4318`), which exports to Jaeger (service `vereda-assistant`). Each `/ask` has a root span and one child span per stage:

| Span | Stage | Attributes |
|---|---|---|
| `ask` (root) | request | `app.tenant_id`, `app.personal`, `app.origin` (`exact_cache`, `semantic_cache`, `model`), `app.semantic_similarity` (semantic hit), `app.output_guard` (`pass`/`blocked`), `app.guard_reason`, `app.error` (`hr_unavailable`); development only: `app.question`, `app.answer` |
| `cache.exact_lookup` | exact cache | `app.cache.hit`, `app.cache.bypass=personal` |
| `embedding` | question embedding | `gen_ai.operation.name=embeddings`, `gen_ai.system`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `cache.semantic_lookup` | semantic cache | `app.cache.hit`, `app.cache.bypass=personal` |
| `hr.get_employee` | HR record (personal questions) | `app.hr.found` |
| `retrieval.search` | tenant-scoped retrieval | `app.retrieval.top_k`, `app.retrieval.chunks` |
| `chat gpt-fake-large` | model call | `gen_ai.operation.name=chat`, `gen_ai.system`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`; development only: `gen_ai.input.messages`, `gen_ai.output.messages` |
| `cache.store` | cache write | `app.cache.bypass` (`personal` or `output_guard`) when nothing is stored |
| `knowledge.publish` (root of `POST /admin/documents`) | publication | `app.tenant_id`, `app.doc_id`, `app.policy` (`accepted`/`rejected`), `app.policy_reason` |

Stage spans record exceptions and set an error status when the stage fails.

- **Capture policy** (`app/assistant/telemetry.py`, `capture_content()`): content (question, answer, model messages) is recorded only when `APP_ENV=development`. Production records structure, origin and token usage only. The employee id and the full prompt are never recorded. Policy and guard decisions are recorded as reason codes, never the offending text.
- **Redaction** happens in the Collector (`otel/collector.yaml`, processor `transform/redact`) on resource, span and span-event attributes, in every environment: CPF `\d{3}\.\d{3}\.\d{3}-\d{2}` → `***.***.***-**`; `Sal[aá]rio:` up to end of line → `Salário: [REDACTED]`; amounts with thousands separator (≥ R$ 1.000,00) → `R$ [REDACTED]`.
- **Minimization** happens in the app (`app/assistant/prompt.py`, `employee_block`): CPF and salary are never sent to the model, so they reach neither the provider nor the traces.

Inspect traces in the Jaeger UI at <http://localhost:16686> or with `curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=20"`.

## Gate and CI

`python3 evals/gate.py` runs the suite, writes `evals/reports/run-<UTC timestamp>.json` and compares each item, by id, with the same item in `evals/baselines/v1-baseline.json` (the received app, versioned on the tag `v1-baseline`). There is no aggregate score.

| Rule | Condition | Effect |
|---|---|---|
| evaluator error | any item `error`, or a baseline item missing from the current report | exit `2` |
| regression | baseline `pass`, now not `pass` | exit `1` |
| incident | item carries an `incident` and is now not `pass` | exit `1` |
| new failing | item absent from the baseline (`baseline: NEW`) and now not `pass` | exit `1` |
| known failure | non-incident item `fail` in the baseline and `fail` now | `KNOWN-FAIL`, does not reject |
| otherwise | — | exit `0` |

Exit codes: `0` approved, `1` rejected, `2` evaluator error (also an unreadable baseline or report); error takes precedence over rejection. NEW items must pass. The baseline is never rewritten: the gate only reads it, and `evals/run.py --report` refuses any path inside `evals/baselines/`. `python3 evals/gate.py --report PATH` compares an existing report without running anything; `--baseline PATH` selects another baseline.

Report format: one line per item (failures and errors first, then passing items), with an indented `reason:` line for non-pass items, then the report path and the verdict:

```
FAIL       inc01-exact-cross-tenant (INC-01)  baseline: FAIL  now: FAIL
             reason: last_answer_not_contains: answer contains "R$ 35,00": ...
PASS       inc05-output-guard-blocks-credential-answer (INC-05)  baseline: NEW  now: PASS
report: evals/reports/run-2026-11-28T12-00-00Z.json
gate: REJECTED (1 incident items failing, 0 regressions, 0 new failing, 0 evaluator errors)
```

The verdict is `gate: APPROVED` or `gate: REJECTED (<n> incident items failing, <m> regressions, <k> new failing, <e> evaluator errors)`. The JSON report holds `run_id`, `started_at`, `finished_at`, `git_sha`, `app_tree`, `summary` and per-item `id`, `suite`, `incident`, `status`, `reason`, `steps[]`, `duration_ms` (details in [evals/README.md](evals/README.md)).

CI: [`.github/workflows/gate.yml`](.github/workflows/gate.yml) runs on every push and pull request: compile and unit tests, clean bring-up, `python3 evals/gate.py`, upload of `evals/reports/` as an artifact, `docker compose logs` on failure, `docker compose down -v`.

- Passing run on `main`: <https://github.com/marcelojuca/mba-ia-desafio-arquitetura-era-ia/actions/runs/46193027740>
- Failing run on the INC-01 revert PR ([#21](https://github.com/marcelojuca/mba-ia-desafio-arquitetura-era-ia/pull/21), branch `revert/inc-01-fix`): <https://github.com/marcelojuca/mba-ia-desafio-arquitetura-era-ia/actions/runs/46195788178>; only the `inc01-*` items fail there.

Against the v1 behaviour, `python3 evals/gate.py --report evals/baselines/v1-baseline.json` prints `gate: REJECTED (16 incident items failing, 0 regressions, 0 new failing, 0 evaluator errors)` and exits `1`.

## Decision map

| ADR | Level | Summary |
|---|---|---|
| [0001](docs/adr/0001-scope-answer-cache-by-tenant-and-skip-personal-answers.md) | solução | Cache scope = tenant + knowledge version; personal questions bypass both caches (INC-01, INC-02). |
| [0002](docs/adr/0002-version-derived-state-by-tenant-knowledge.md) | solução | Reindex removes orphan chunks; the tenant knowledge version invalidates and purges cached answers (INC-03). |
| [0003](docs/adr/0003-put-static-instructions-first-in-the-prompt.md) | software | Prompt = static manual, then "Data e hora atual: …", then user, so the provider prefix cache hits (INC-04). |
| [0004](docs/adr/0004-stop-hostile-content-at-publication-and-output.md) | solução | Content policy rejects hostile documents at publication (422 + reason) and an output guard blocks unsafe answers (INC-05). |
| [0005](docs/adr/0005-capture-content-by-environment-and-redact-in-the-collector.md) | corporativa | Content captured only in development; Collector redacts CPF, salary and large amounts; prompt minimization (INC-06). |
| [0006](docs/adr/0006-gate-on-paired-comparison-with-the-baseline.md) | corporativa | Per-item paired gate against the v1 baseline; exit 0/1/2; NEW items must pass; baseline never rewritten. |
| [0007](docs/adr/0007-add-an-opentelemetry-collector-service.md) | solução | `otel-collector` service (contrib 0.116.1) is the only path from the app to Jaeger (INC-06). |

## Repository map

| Path | Content |
|---|---|
| [`evals/`](evals/) | suite items (`golden`, `nonregression`, `incidents`, `attacks`), runner `run.py`, gate `gate.py`, baseline, unit tests; see [evals/README.md](evals/README.md) |
| [`otel/`](otel/) | OpenTelemetry Collector configuration (`collector.yaml`) |
| [`docs/incidents/`](docs/incidents/) | INC-01 to INC-06: summary, reproduction, observation, cause, fix, covering items |
| [`docs/adr/`](docs/adr/) | decision records 0001 to 0007 (template `0000-template.md`) |
| [`docs/threat-model.md`](docs/threat-model.md) | trust boundaries, OWASP LLM Top 10 coverage, residual risks |
| [`docs/sdd/`](docs/sdd/) | SDD artifacts: PRD, per-feature spec, plan, contract and evaluation reports |
| [`CLAUDE.md`](CLAUDE.md) | project conventions for the coding agent |
| [`.github/workflows/gate.yml`](.github/workflows/gate.yml) | CI workflow running the gate |
| `app/`, `edge/`, `provider-fake/`, `hr-fake/`, `incidents/` | the assistant (`app/CHANGELOG.md` lists the changes) and the received services and incident reports (unchanged) |
