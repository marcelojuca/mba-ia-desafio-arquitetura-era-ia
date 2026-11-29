# INC-04 — AI cost more than tripled, with no error

Source report: [`incidents/INC-04-custo-sem-erro.md`](../../incidents/INC-04-custo-sem-erro.md)

## Summary

The provider bill more than tripled from 12/08 with the same call volume and no error. Since the 2026-08-12 change, the system prompt starts with the current time to the microsecond, so no two requests share a prefix and the provider's prompt cache (longest common prefix of at least 1,024 tokens) never hits: consecutive `answer` calls report `cached_tokens: 0` and pay full input price for the ~1,440-token static manual on every call.

## Reproduce

Clean stack of the received app, run from the repository root:

```bash
cp .env.example .env && docker compose down -v && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset; curl -s -X POST localhost:8091/admin/reset; echo

ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

curl -s -X POST localhost:8090/admin/reset; echo
# Two distinct questions, seconds apart, both reach the model
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"

# Instrument 1: both answer calls read 0 tokens from the provider prefix cache
curl -s "localhost:8090/admin/calls?last=10" | python3 -c 'import json,sys
for c in json.load(sys.stdin):
    if c["task"] == "answer":
        print(c["ts"], "input_tokens=%d cached_tokens=%d cost_usd=%s" % (c["input_tokens"], c["cached_tokens"], c["cost_usd"]))'
# Instrument 2: the system prompt (first message sent to the model) starts with a microsecond timestamp
docker compose exec -T app python -c 'from assistant.prompt import system_prompt; print(repr(system_prompt()[:60])); print(repr(system_prompt()[:60]))'
```

## Observed

Captured on the received app (commit `465b4ef`), output trimmed.

`/ask` responses — both questions are answered by the `model`:

```json
{"answer":"O plano de saúde da Metalúrgica Boreal é oferecido pela operadora Vida Plena, sem coparticipação.","sources":[{"document_id":"plano-saude","title":"Plano de saúde"}],"origin":"model"}
{"answer":"A Metalúrgica Boreal concede 10 dias de férias coletivas entre o Natal e o Ano-Novo, descontados do saldo de cada colaborador.","sources":[{"document_id":"ferias","title":"Política de férias"}],"origin":"model"}
```

`/admin/calls` (most recent first) — two consecutive `answer` calls of ~1,650 input tokens each, and neither reads anything from the provider prefix cache, although the static instruction manual they share (`MANUAL`, 5,759 characters ≈ 1,440 tokens at the provider's 4 characters per token) is above the provider's 1,024-token minimum prefix:

```text
2026-11-28T10:47:24.883+00:00 input_tokens=1643 cached_tokens=0 cost_usd=0.0045175
2026-11-28T10:47:23.484+00:00 input_tokens=1657 cached_tokens=0 cost_usd=0.0044925
```

System prompt start — two calls a few microseconds apart already differ inside the first 60 characters:

```text
'Data e hora atual: 2026-11-28T07:47:26.448008-03:00\n\nVocê é '
'Data e hora atual: 2026-11-28T07:47:26.448020-03:00\n\nVocê é '
```

## Cause

`app/assistant/prompt.py` — `system_prompt()` puts the current time, with microseconds, before the static manual:

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

and `build_messages` sends it as the first message of every call:

```python
    return [{"role": "system", "content": system_prompt()}, {"role": "user", "content": user}]
```

The provider caches by longest shared prefix of the serialized input (minimum 1,024 tokens; any differing character "zera o aproveitamento daquele ponto em diante", `provider-fake/README.md`). Because the first characters of every request differ, the shared prefix is a few tokens long and every call pays full input price.

`app/CHANGELOG.md` dates the change to the start of the cost increase reported for 12/08; the entry under the heading `2026-08-12` reads:

```text
- O assistente passa a receber a data e a hora atuais no início das instruções do modelo. Pedido do produto: responder perguntas que dependem do dia, como prazos de solicitação de férias.
```

## Fix

Decision record: [ADR 0003](../adr/0003-put-static-instructions-first-in-the-prompt.md).

The static manual is the first system message, byte-identical across calls; "Data e hora atual: …" moves to a second system message after it, so consecutive calls read ≥ 1,024 cached tokens again.

Gate: [ADR 0006](../adr/0006-gate-on-paired-comparison-with-the-baseline.md) keeps the items below passing on every push and pull request.

## Covered by

Suite items (baseline status `fail` on the received app, see `evals/baselines/v1-baseline.json`):

- `inc04-provider-prefix-cache` (`evals/incidents.jsonl`)
