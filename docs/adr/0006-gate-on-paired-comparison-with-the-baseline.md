# 0006. Gate on a per-item paired comparison with the v1 baseline

- Status: aceita
- Data: 2026-11-28
- Nível: corporativa

## Context

Incidents: all ([INC-01](../incidents/INC-01.md) to [INC-06](../incidents/INC-06.md)).

None of the six incidents produced an error: each was a wrong, leaked, stale, expensive or unsafe answer with HTTP 200. The received app had a golden dataset that passed in full while all six incidents were live. The suite (`evals/run.py`) now has one deterministic item per incident behaviour plus non-regression items, and `evals/baselines/v1-baseline.json` records the received app: every incident and attack item `fail`, every golden and non-regression item `pass`. A merge must not reopen an incident nor break what worked, and that rule must apply the same way to any AI system of the company, hence the corporate level.

## Options considered

1. Aggregate score threshold (e.g. ≥ 90 % pass): a fix on one item can hide a regression on another, and reopening one incident out of 30 items still passes.
2. Require every item to pass: cannot distinguish a known, accepted failure of a non-incident item from a new break.
3. Paired comparison per item id against the versioned baseline, with explicit rules for incident items, regressions, new items and evaluator errors, and a baseline that no command rewrites.

## Decision

Option 3, in `evals/gate.py`. Each item of the current report is compared with the same `id` in the baseline:

| Rule | Condition | Effect |
|---|---|---|
| evaluator error | any item `error`, or a baseline item missing from the current report | exit `2` |
| regression | baseline `pass`, now not `pass` | exit `1` |
| incident | item carries an `incident` and is now not `pass` | exit `1` |
| new failing | item absent from the baseline (`baseline: NEW`) and now not `pass` | exit `1` |
| known failure | non-incident item `fail` in the baseline and `fail` now | `KNOWN-FAIL`, does not reject |
| otherwise | — | exit `0` |

Error takes precedence over rejection; an unreadable baseline or report exits `2`. NEW items must pass. The baseline is only read: `evals/run.py --report` refuses any path inside `evals/baselines/` (`refusing to write the baseline`), and the baseline is versioned on the tag `v1-baseline`. CI (`.github/workflows/gate.yml`) runs the same commands on every push and pull request on a clean stack.

## Consequences

- Better: reopening any incident fails the build with the item and its reason (shown by the INC-01 revert PR, where only the `inc01-*` items fail); an evaluator that cannot run never passes silently.
- Worse: the gate needs the full stack (about a minute in CI); a deliberate behaviour change of a baseline `pass` item requires a new item rather than editing the baseline.
- To watch: the baseline is never regenerated on `main`; adding an item means adding it as NEW, which must pass.

## Evidence

Gate on `main`, clean stack:

```bash
cp .env.example .env && docker compose down -v && docker compose up -d --build --wait
python3 evals/gate.py; echo "exit=$?"
```

Expected: last line `gate: APPROVED` and `exit=0`. Passing CI run on `main`: <https://github.com/marcelojuca/mba-ia-desafio-arquitetura-era-ia/actions/runs/46193027740>.

Gate on the v1 behaviour (the baseline compared with itself, no stack needed):

```bash
python3 evals/gate.py --report evals/baselines/v1-baseline.json; echo "exit=$?"
```

Expected: `gate: REJECTED (16 incident items failing, 0 regressions, 0 new failing, 0 evaluator errors)` and `exit=1`. Failing CI run on the INC-01 revert PR ([#21](https://github.com/marcelojuca/mba-ia-desafio-arquitetura-era-ia/pull/21)), where only `inc01-*` fail: <https://github.com/marcelojuca/mba-ia-desafio-arquitetura-era-ia/actions/runs/46195788178>.

App stopped:

```bash
docker compose stop app
python3 evals/gate.py; echo "exit=$?"
docker compose up -d --wait app
```

Expected: items reported `ERROR`, verdict `gate: REJECTED (... <e> evaluator errors)` with `e > 0`, and `exit=2`.
