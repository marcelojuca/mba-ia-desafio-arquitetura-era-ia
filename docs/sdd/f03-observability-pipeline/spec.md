# Spec: F03. Observability Pipeline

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

**What:** Put an OpenTelemetry Collector between the app and Jaeger, instrument `/ask` with one span per stage (GenAI semantic conventions on the model call), decide content capture by a single `APP_ENV` switch, and redact CPF and salary in the Collector in every environment. Data minimization in the prompt: the employee block sent to the model drops CPF and salary.

**Why:** INC-06 (CPF and salary in production traces) and the inability to attribute a wrong answer to a stage. The Collector is the last barrier before the backend and protects even against content captured by mistake later; the app decides what to capture.

**Scope:**

**Included:**
- `otel-collector` compose service and `otel/collector.yaml`; app exports only to it; Collector exports to Jaeger.
- Stage spans, root attributes, GenAI attributes, environment-based content capture.
- Collector `transform` redaction (CPF, `Salário:` lines, amounts ≥ R$ 1.000,00) on span attributes, span event attributes and resource attributes.
- `APP_ENV: ${APP_ENV:-production}` in compose; `APP_ENV=production` line in `.env.example`.
- Employee block minimization (fixes R05).
- Input contract: F02 INC-06 items (`inc06-*`) as acceptance; output contract (to F04): span helper and span names.

**Excluded:** cache, index, defense changes (F04–F06); metrics, logs pipelines, tail sampling.

[Back to Table of Contents](#table-of-contents)

## 2. Architecture Impact

```mermaid
graph TD
    A["app (vereda-assistant)"] -->|"OTLP/HTTP :4318"| C["otel-collector"]
    T["evals OTLP probe (host :4318)"] --> C
    C -->|"transform/redact"| C2["batch"]
    C2 -->|"OTLP/gRPC :4317"| J["jaeger"]
    J --> U["Jaeger UI/API :16686"]
```

Span tree of a model-answered `/ask`:

```mermaid
graph TD
    R["ask (root)"] --> E1["cache.exact_lookup"]
    R --> EM["embedding"]
    R --> E2["cache.semantic_lookup"]
    R --> H["hr.get_employee (personal only)"]
    R --> RS["retrieval.search"]
    R --> L["chat gpt-fake-large"]
    R --> S["cache.store"]
```

[Back to Table of Contents](#table-of-contents)

## 3. Technical Decisions

| Decision | Chosen Approach | Alternative Considered | Trade-off |
|---|---|---|---|
| Collector image | `otel/opentelemetry-collector-contrib:0.116.0` (has `transform` processor) | core image | Larger image; contrib needed for OTTL |
| Collector readiness | No healthcheck (distroless image); app `depends_on: otel-collector: service_started`; a bad config makes the container exit 1 and `up --wait` fail | `health_check` extension + sidecar probe | Simpler; failure is still loud |
| Host port 4318 | Published, so the suite's OTLP probe can prove Collector redaction independently of the app | internal only | One more host port (documented) |
| Redaction location | Collector `transform/redact` processor, OTTL `replace_all_patterns` over `attributes` in `span`, `spanevent` and `resource` contexts | `redaction` processor (allow/block keys) | Pattern-based on values; keys may change tomorrow |
| Redaction patterns | CPF `\d{3}\.\d{3}\.\d{3}-\d{2}` → `***.***.***-**`; `Sal[aá]rio:[^\n]*` → `Salário: [REDACTED]`; `R\$\s?\d{1,3}(\.\d{3})+,\d{2}` → `R$ [REDACTED]` | key deny-list | Over-redacts any amount ≥ R$ 1.000,00 in dev traces; hr-fake salaries are the only such amounts in the domain |
| Capture switch | `APP_ENV` only (`development` captures content; anything else captures none) | `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT` | One knob, matches requirement "decided by environment, in one configuration" |
| GenAI attributes | `gen_ai.operation.name=chat`, `gen_ai.system=openai`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`; dev: `gen_ai.input.messages`, `gen_ai.output.messages` (JSON strings) | span events per message | Attributes are searchable in Jaeger |
| Minimization | Employee block keeps name, vacation balance, benefits; CPF and salary never sent to the model | redact only in telemetry | Removes PII from the prompt and the provider too; no golden item needs them |
| Span helper | `telemetry.stage(name, **attrs)` context manager setting attributes, recording exceptions | decorators | Explicit at call sites in `main.ask` |

### Root span `ask` attributes

| Attribute | Env | Value |
|---|---|---|
| `app.tenant_id` | all | tenant |
| `app.origin` | all | `exact_cache` \| `semantic_cache` \| `model` |
| `app.personal` | all | bool |
| `app.question`, `app.answer` | development | raw text |

Removed in every environment: `app.employee_id`, `app.prompt`, `app.total_tokens` (replaced by GenAI usage attributes).

[Back to Table of Contents](#table-of-contents)

## 4. Component Overview

| File Path | New/Modified | Purpose | Key Responsibilities |
|---|---|---|---|
| `otel/collector.yaml` | New | Collector config | OTLP receiver (HTTP 4318, gRPC 4317), `transform/redact`, `batch`, OTLP exporter to `jaeger:4317` (insecure) |
| `compose.yaml` | Modified | Stack | `otel-collector` service (`4318:4318`, config mount); app `APP_ENV: ${APP_ENV:-production}`, `OTEL_EXPORTER_OTLP_ENDPOINT: http://otel-collector:4318`, depends on collector |
| `.env.example` | Modified | Config | `APP_ENV=production` with comment |
| `app/assistant/telemetry.py` | Modified | Telemetry | `setup()`, `capture_content()`, `stage()` helper |
| `app/assistant/main.py` | Modified | Flow | stage spans around each step; root attributes per table |
| `app/assistant/llm.py` | Modified | Model client | `chat gpt-fake-large` span with GenAI attributes; dev message capture |
| `app/assistant/prompt.py` | Modified | Prompt | employee block without CPF/salary |
| `app/assistant/config.py` | Modified | Config | default OTLP endpoint `http://otel-collector:4318` |
| `app/CHANGELOG.md` | Modified | History | entry for telemetry policy |

[Back to Table of Contents](#table-of-contents)

## 5. API Contracts

No route change. Collector endpoint for the host: `POST http://localhost:4318/v1/traces` (OTLP/HTTP, protobuf or JSON).

Environment switch:

| Command | Effect |
|---|---|
| `docker compose up -d --build --wait` | production (default) |
| `APP_ENV=development docker compose up -d --wait app` | recreate only `app` in development |
| `docker compose up -d --wait app` | back to production |

[Back to Table of Contents](#table-of-contents)

## 6. Data Model

No schema change. Migration command: none.

[Back to Table of Contents](#table-of-contents)

## 7. Testing Strategy

The app image ships no test runner and the host has no OpenTelemetry SDK, so verification is black-box through the Collector and Jaeger, with the F02 suite as the regression net.

| Test File | Test Type | Target | Coverage Goal |
|---|---|---|---|
| `evals/incidents.jsonl` (`inc06-*`) | Suite | traces through the Collector | the four INC-06 items pass |
| `evals/test_suite.py` | Unit | evaluator logic (unchanged) | still passes |

| Scenario | Description | Assertions |
|---|---|---|
| production capture | ask a personal question in production | Jaeger has no question text, no `gen_ai.input.messages` |
| development capture | `APP_ENV=development` app, ask a question | `gen_ai.input.messages` contains `Data e hora atual:` |
| minimization | inspect `gen_ai.input.messages` in development for a personal question | no `CPF:` and no `Salário:` lines |
| v1 app behind Collector | `git checkout --no-overlay v1-baseline -- app`, personal questions | CPF/salary regex has 0 matches in Jaeger |

[Back to Table of Contents](#table-of-contents)

## Assumptions

- `0.116.0` contrib supports OTTL `replace_all_patterns(attributes, "value", …)` in `span`, `spanevent` and `resource` contexts. Confidence: high.
- In collector YAML, `${…}` is env expansion: no capture groups are used in replacements, so no `$${1}` is needed; OTTL strings use double quotes inside single-quoted YAML, backslashes doubled. Confidence: high.
- Quality gates: compile, evals unit tests, suite subset `python3 evals/run.py --only inc06-no-pii-in-traces,inc06-no-content-in-production,inc06-stage-spans,inc06-collector-redacts`. Confidence: high.

[Back to Table of Contents](#table-of-contents)
