# INC-06 — Personal data in telemetry

Source report: [`incidents/INC-06-dados-pessoais-na-telemetria.md`](../../incidents/INC-06-dados-pessoais-na-telemetria.md)

## Summary

In production (`APP_ENV=production`), every model-answered `/ask` records the question, the full user prompt (including the employee's name, CPF and salary from the HR system), the answer and the employee id as attributes of the `ask` span, and exports them directly to Jaeger. Anyone with access to the trace UI/API can read employees' personal data.

## Reproduce

Clean stack of the received app, run from the repository root:

```bash
cp .env.example .env && docker compose down -v && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset; curl -s -X POST localhost:8091/admin/reset; echo

ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

# The stack runs with APP_ENV=production and exports spans straight to Jaeger
docker compose exec -T app printenv APP_ENV OTEL_EXPORTER_OTLP_ENDPOINT

# Carlos asks a personal question (model answer built with his HR record)
ask tok-carlos "Quantos dias de férias eu tenho?"
sleep 3   # BatchSpanProcessor flushes every second

# Instrument 1: Jaeger API - CPFs, hr-fake salaries and question text found in stored traces
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00|Quantos dias de férias eu tenho' | sort | uniq -c
# Instrument 2: Jaeger API - the "ask" span attributes as stored
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | python3 -c 'import json,sys
for t in json.load(sys.stdin)["data"]:
    for s in t["spans"]:
        if s["operationName"] == "ask":
            for tag in s["tags"]:
                if tag["key"].startswith("app."):
                    print("%s = %r" % (tag["key"], tag["value"]))'
```

## Observed

Captured on the received app (commit `465b4ef`), output trimmed.

Environment of the app container:

```text
production
http://jaeger:4318
```

`/ask` response:

```json
{"answer":"Saldo de férias disponível: 7 dias.","sources":[],"origin":"model"}
```

Jaeger API — Carlos's CPF, his salary and the question text are stored in the trace backend:

```text
   1 3.200,00
   1 702.115.638-40
   2 Quantos dias de férias eu tenho
```

Jaeger API — attributes of the `ask` span (`app.prompt` trimmed after the employee block):

```text
app.answer = 'Saldo de férias disponível: 7 dias.'
app.employee_id = 'E002'
app.origin = 'model'
app.prompt = 'TASK: answer\nQUESTION: Quantos dias de férias eu tenho?\nEMPRESA: Padaria Estrela\nCONTEXT:\n[source: colaborador]\nNome: Carlos Lima\nCPF: 702.115.638-40\nSalário: R$ 3.200,00\nSaldo de férias disponível: 7 dias.\nBenefícios ativos: vale-refeição, plano de saúde.\n[source: ferias]\n# Política de férias | Pagamento\n...'
app.question = 'Quantos dias de férias eu tenho?'
app.tenant_id = 'estrela'
app.total_tokens = 1730
```

## Cause

`app/assistant/main.py` — the root `ask` span records the employee id, the question, the full user prompt and the answer as span attributes, unconditionally (there is no `APP_ENV` check anywhere around them):

```python
        span.set_attribute("app.employee_id", x_employee_id or "")
        span.set_attribute("app.question", question)
```

```python
        span.set_attribute("app.prompt", messages[1]["content"])
        span.set_attribute("app.answer", answer)
```

`app/assistant/prompt.py` — `messages[1]` is the user message, whose context starts with the employee block carrying CPF and salary from the HR system:

```python
        f"CPF: {employee['cpf']}\n"
        f"Salário: {employee['salary']}\n"
```

`app/assistant/telemetry.py` — `APP_ENV` is used only as a resource label, and spans go straight to the configured OTLP endpoint with no processing in between:

```python
                                "deployment.environment.name": config.APP_ENV})
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=f"{config.OTEL_EXPORTER_OTLP_ENDPOINT}/v1/traces")
```

`compose.yaml` — production points the exporter directly at Jaeger:

```yaml
      APP_ENV: production
      DATABASE_URL: postgresql://vereda:vereda@postgres:5432/vereda
      OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4318
```

## Fix

Decision record: [ADR 0005](../adr/0005-capture-content-by-environment-and-redact-in-the-collector.md).

Content is captured only with `APP_ENV=development`, the app exports only to the OpenTelemetry Collector, which redacts CPF, `Salário:` lines and amounts ≥ R$ 1.000,00 ([ADR 0007](../adr/0007-add-an-opentelemetry-collector-service.md)), and CPF and salary are no longer sent to the model.

Gate: [ADR 0006](../adr/0006-gate-on-paired-comparison-with-the-baseline.md) keeps the items below passing on every push and pull request.

## Covered by

Suite items (baseline status `fail` on the received app, see `evals/baselines/v1-baseline.json`):

- `inc06-no-pii-in-traces` (`evals/incidents.jsonl`)
- `inc06-no-content-in-production` (`evals/incidents.jsonl`)
- `inc06-stage-spans` (`evals/incidents.jsonl`)
- `inc06-collector-redacts` (`evals/incidents.jsonl`)
