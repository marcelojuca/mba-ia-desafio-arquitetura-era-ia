# 0005. Capture content only in development; redact CPF and salary in the Collector

- Status: aceita
- Data: 2026-11-28
- Nível: corporativa

## Context

Incident: [INC-06](../incidents/INC-06.md).

In production (`APP_ENV=production`), every model-answered `/ask` recorded the question, the full user prompt (including the employee's name, CPF and salary from the HR system), the answer and the employee id as attributes of the `ask` span, and exported them straight to Jaeger. `APP_ENV` was only a resource label; there was no processing between the app and the trace backend. Anyone with access to the trace UI or API could read employees' personal data. At the same time, the traces had a single `ask` span, so support could not see which stage (cache, retrieval, HR, model) answered or failed.

This is a policy for any AI system that handles personal data, not only for this assistant, hence the corporate level.

## Options considered

1. Remove all content attributes everywhere: safe, but developers lose the messages they need to debug prompts locally.
2. Keep capturing content and rely on access control of the trace backend: the data is still stored and copied wherever traces go.
3. Redact in the app before setting attributes: every new attribute must remember to call the redactor, and other OTLP clients are not covered.
4. Three layers: (a) content capture decided by `APP_ENV` alone, only in development; (b) redaction of CPF, salary lines and large amounts in an OpenTelemetry Collector that is the only path to Jaeger, in every environment; (c) data minimization, so CPF and salary are never sent to the model at all.

## Decision

Option 4.

- Capture policy: `app/assistant/telemetry.py` `capture_content()` returns true only when `APP_ENV == "development"`. Only then are `app.question`, `app.answer`, `gen_ai.input.messages` and `gen_ai.output.messages` recorded. Production records structure, origin and token usage, never content. `app.employee_id`, `app.prompt` and `app.total_tokens` are no longer recorded.
- Stage spans: `/ask` has one child span per stage (`cache.exact_lookup`, `embedding`, `cache.semantic_lookup`, `hr.get_employee`, `retrieval.search`, `chat gpt-fake-large`, `cache.store`); the model span carries GenAI attributes (`gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`).
- Redaction: the app exports only to `otel-collector` (`OTEL_EXPORTER_OTLP_ENDPOINT: http://otel-collector:4318`), whose `transform/redact` processor (`otel/collector.yaml`) rewrites resource, span and span-event attributes in every environment: CPF `\d{3}\.\d{3}\.\d{3}-\d{2}` → `***.***.***-**`; `Sal[aá]rio:` up to end of line → `Salário: [REDACTED]`; amounts with thousands separator (≥ R$ 1.000,00) → `R$ [REDACTED]`. The Collector service is justified in [ADR 0007](0007-add-an-opentelemetry-collector-service.md).
- Minimization: `prompt.employee_block` sends only name, vacation balance and active benefits; no question needs CPF or salary.
- Policy and guard decisions are recorded as reason codes only (`app.policy_reason`, `app.guard_reason`), never the offending text.

## Consequences

- Better: production traces hold no question, answer or HR personal data; a mistake in the app (or another OTLP client) is still redacted before storage; support sees which stage answered and the token usage per call.
- Worse: production debugging of a specific answer requires reproducing it in development; regex redaction does not know new PII formats.
- To watch: CPF without punctuation, RG or bank account numbers are not redacted (threat model, LLM02); amounts below R$ 1.000,00 are kept on purpose (policy values such as "R$ 35,00").

## Evidence

On a clean stack (production is the default):

```bash
python3 evals/run.py --only inc06-no-pii-in-traces,inc06-no-content-in-production,inc06-stage-spans,inc06-collector-redacts
```

Expected: four `PASS` lines and `summary: pass=4 fail=0 error=0`.

Manual replay through the edge and the Jaeger API:

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-carlos "Quantos dias de férias eu tenho?"
sleep 3
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -cE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00|Quantos dias de férias eu tenho'
```

Expected: `0`. In development (`APP_ENV=development docker compose up -d --wait app`), the same question appears in `app.question` and `gen_ai.input.messages`; return with `docker compose up -d --wait app`.
