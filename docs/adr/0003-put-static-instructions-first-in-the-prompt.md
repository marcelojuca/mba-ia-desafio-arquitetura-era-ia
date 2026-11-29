# 0003. Keep the static manual as the prompt prefix; date and time after it

- Status: aceita
- Data: 2026-11-28
- Nível: software

## Context

Incident: [INC-04](../incidents/INC-04.md).

The provider bill went from US$ 1,59/day (01/08 to 11/08, 1.180 calls/day) to US$ 5,43/day (12/08 to 31/08, 1.210 calls/day): same volume, no error. The 2026-08-12 change (`app/CHANGELOG.md`) put "Data e hora atual: <ISO-8601 with microseconds>" at the start of the system prompt, before the static instruction manual (`MANUAL`, 5.759 characters ≈ 1,440 tokens at the provider's 4 characters per token).

The provider caches the longest shared prefix of the serialized input, with a minimum of 1,024 tokens; any differing character ends the reusable prefix at that point. With the timestamp first, no two requests shared a prefix, and consecutive `answer` calls reported `cached_tokens: 0` and paid full input price on every call. With the manual first, they share ≈ 1,440 tokens, above the 1,024 minimum.

The product requirement behind the change (answering date-dependent questions, such as vacation request deadlines) is legitimate and must be kept.

## Options considered

1. Remove the date and time from the prompt: restores the cache but drops the product feature.
2. Round the timestamp (e.g. to the day) and keep it first: the prefix is shared only within the same day, and the first call of each day and every change of the format still breaks the whole prefix.
3. Send the static manual as the first `system` message, byte-identical across calls, and the date and time as a second `system` message after it; the variable parts (date, user message with question and context) all come after the static prefix.

## Decision

Option 3. `app/assistant/prompt.py`: `system_messages()` returns `[{"role": "system", "content": MANUAL}, {"role": "system", "content": "Data e hora atual: <ISO-8601 BRT>"}]` and `build_messages` returns `[static manual, date and time system message, user]`. The date and time are still sent on every call.

## Consequences

- Better: consecutive answer calls read ≈ 1,440 tokens from the provider cache again (`cached_tokens ≥ 1024`), bringing the cost back to the pre-12/08 level without losing the feature.
- Worse: nothing measurable; the model receives the date in a second system message instead of the first line.
- To watch: any future edit that puts per-request content before `MANUAL`, or makes `MANUAL` itself vary (interpolated tenant, date, employee), breaks the cache again with no error. `inc04-provider-prefix-cache` catches it in the gate.

## Evidence

On a clean stack:

```bash
python3 evals/run.py --only inc04-provider-prefix-cache
```

Expected: `PASS  inc04-provider-prefix-cache  (INC-04)` and `summary: pass=1 fail=0 error=0`.

Manual replay (two different model questions, then provider-fake calls, most recent first):

```bash
curl -s -X POST localhost:8090/admin/reset; echo
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10" | python3 -c 'import json,sys
for c in json.load(sys.stdin):
    if c["task"] == "answer":
        print(c["ts"], "input_tokens=%d cached_tokens=%d cost_usd=%s" % (c["input_tokens"], c["cached_tokens"], c["cost_usd"]))'
```

Expected: the most recent `answer` call shows `cached_tokens` ≥ 1024 (the received app showed `cached_tokens=0` on both).
