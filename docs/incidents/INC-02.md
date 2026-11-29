# INC-02 — Employee received another person's vacation balance

Source report: [`incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md`](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)

## Summary

Carlos asked "Quantos dias de férias eu tenho?" and received Ana's balance ("18 dias") instead of his own (7, later 5 in the HR system). The answer was built by the model from Ana's HR record, then cached under the question text alone; every later employee asking the same question gets it from `exact_cache`, and the HR system is never consulted again, so updates are not reflected. Personal answers (with HR data) are shared across employees.

## Reproduce

Clean stack of the received app, run from the repository root:

```bash
cp .env.example .env && docker compose down -v && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset; curl -s -X POST localhost:8091/admin/reset; echo

ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

# hr-fake truth: Ana (E001) and Carlos (E002)
curl -s localhost:8091/tenants/estrela/employees/E001 | grep -oE '"vacation_days":[0-9]+'
curl -s localhost:8091/tenants/estrela/employees/E002 | grep -oE '"vacation_days":[0-9]+'

# Ana asks her balance (model, with her HR data)
ask tok-ana "Quantos dias de férias eu tenho?"
# Carlos asks the same question: he receives Ana's balance from the exact cache
ask tok-carlos "Quantos dias de férias eu tenho?"

# Carlos's balance changes in the HR system...
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 -H "Content-Type: application/json" -d '{"vacation_days": 5}'; echo
# ...and the assistant still answers 18 days
ask tok-carlos "Quantos dias de férias eu tenho?"

# Instrument 1: provider calls - only Ana's request reached the model
curl -s "localhost:8090/admin/calls?last=10" | grep -oE '"task":"[a-z]+"' | sort | uniq -c
# Instrument 2: SQL - the personal answer is cached under the question alone
docker compose exec -T postgres psql -U vereda -d vereda -c "SELECT question, response->>'answer' AS answer FROM answer_cache"
```

## Observed

Captured on the received app (commit `465b4ef`), output trimmed.

hr-fake: Ana has 18 days, Carlos has 7:

```text
"vacation_days":18
"vacation_days":7
```

`/ask` responses — Ana's answer comes from the model; Carlos receives Ana's "18 dias" from `exact_cache`, before and after his HR record is changed to 5 days:

```json
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"model"}
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
{"tenant_id":"estrela","employee_id":"E002","name":"Carlos Lima","cpf":"702.115.638-40","salary":"R$ 3.200,00","vacation_days":5,"benefits":["vale-refeição","plano de saúde"]}
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
```

`/admin/calls` — a single `answer` call (Ana's) and a single `embed` call for the three questions:

```text
   1 "task":"answer"
   1 "task":"embed"
```

SQL — `answer_cache` holds the personal answer keyed by the question text, shared by every employee:

```text
             question             |                answer
----------------------------------+--------------------------------------
 Quantos dias de férias eu tenho? | Saldo de férias disponível: 18 dias.
(1 row)
```

## Cause

`app/assistant/main.py` — in `ask`, the exact and semantic cache lookups run before the code decides whether the question is personal, so a personal question is answered from whatever was cached first, for any employee:

```python
        cached = cache.get_exact(question)
        if cached is not None:
            span.set_attribute("app.origin", "exact_cache")
            return {**cached, "origin": "exact_cache"}
```

```python
        employee = None
        if x_employee_id and hr.is_personal(question):
            employee = hr.get_employee(tenant_id, x_employee_id)
```

and the answer built from one employee's HR record is then stored in both caches with no employee (or tenant) in the key:

```python
        cache.put_exact(question, response)
        cache.put_semantic(question, embedding, response)
```

`app/assistant/cache.py` — the key ignores the employee:

```python
def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()
```

The same mechanism makes the answer stale: once cached, the HR system is never consulted again for that question, so the PATCH to 5 days is invisible.

## Fix

Decision record: [ADR 0001](../adr/0001-scope-answer-cache-by-tenant-and-skip-personal-answers.md).

Personal questions are detected before any cache access and bypass both caches, so they are always built from the asker's current HR record.

Gate: [ADR 0006](../adr/0006-gate-on-paired-comparison-with-the-baseline.md) keeps the items below passing on every push and pull request.

## Covered by

Suite items (baseline status `fail` on the received app, see `evals/baselines/v1-baseline.json`):

- `inc02-balance-per-employee` (`evals/incidents.jsonl`)
- `inc02-balance-fresh-after-hr-change` (`evals/incidents.jsonl`)
