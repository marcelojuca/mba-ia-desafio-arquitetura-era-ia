# 0007. Add the otel-collector service between app and Jaeger

- Status: aceita
- Data: 2026-11-28
- Nível: solução

## Context

Incident: [INC-06](../incidents/INC-06.md). Policy: [ADR 0005](0005-capture-content-by-environment-and-redact-in-the-collector.md).

In the received `compose.yaml` the app exported spans straight to Jaeger (`OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4318`). With no component in between, anything an app put in a span attribute (in INC-06: CPF, salary, question and answer) was stored as is. ADR 0005 requires redaction of CPF, salary lines and large amounts in every environment, independent of the app's own capture policy, so that a mistake in the app, or any other OTLP client, cannot reach the trace backend with personal data.

## Options considered

1. Redact inside the app (a custom `SpanProcessor`): only protects this app's own spans, and a bug in the app disables both the capture policy and the redaction at once.
2. Rely on Jaeger features: Jaeger stores what it receives; it has no attribute rewriting.
3. Add an OpenTelemetry Collector as the only OTLP endpoint, with a `transform` processor that rewrites attributes before exporting to Jaeger.

## Decision

Option 3. `compose.yaml` adds the `otel-collector` service (`otel/opentelemetry-collector-contrib:0.116.1`, config `otel/collector.yaml` mounted read-only, port 4318 published), and the app exports to `http://otel-collector:4318`. The pipeline is `otlp` receiver (HTTP 4318, gRPC 4317) → `transform/redact` → `batch` (1 s) → `otlp` exporter to `jaeger:4317`. `transform/redact` applies `replace_all_patterns` on resource, span and span-event attributes:

| Pattern | Replacement |
|---|---|
| CPF `\d{3}\.\d{3}\.\d{3}-\d{2}` | `***.***.***-**` |
| `Sal[aá]rio:` up to end of line | `Salário: [REDACTED]` |
| `R$` amount with thousands separator (≥ R$ 1.000,00) | `R$ [REDACTED]` |

The image tag is 0.116.1 because the 0.116.0 image ships a dynamically linked binary that does not start; 0.116.1 is the re-published 0.116.0 build (the binary reports 0.116.0).

## Consequences

- Better: redaction is enforced at one place for every OTLP client and every environment; the app and Jaeger stay unchanged; tail processing (sampling, other exporters) can be added in the Collector later.
- Worse: one more service to run and pin; when the Collector is down, spans are dropped (the app does not fail).
- To watch: the patterns only cover the formats listed above; any new PII format needs a new statement in `otel/collector.yaml` and a probe item like `inc06-collector-redacts`.

## Evidence

On a clean stack:

```bash
python3 evals/run.py --only inc06-collector-redacts
```

Expected: `PASS  inc06-collector-redacts  (INC-06)` and `summary: pass=1 fail=0 error=0`. The item sends one OTLP span with `app.probe.cpf = "CPF: 123.456.789-09"` and `app.probe.salary = "Salário: R$ 9.999,99"` to `localhost:4318`, then reads it back from the Jaeger API (`localhost:16686/api/traces?service=vereda-assistant`) and asserts that neither the CPF nor `9.999,99` appears.

Configuration in effect:

```bash
docker compose exec -T app printenv OTEL_EXPORTER_OTLP_ENDPOINT   # http://otel-collector:4318
docker compose ps otel-collector --format '{{.Image}} {{.State}}'  # otel/opentelemetry-collector-contrib:0.116.1 running
```
