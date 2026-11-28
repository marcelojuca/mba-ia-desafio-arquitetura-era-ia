# Vereda RH assistant — fork for the "Arquitetura na Era da IA" exercise

## SDD Settings

| Setting | Value |
|---|---|
| `SDD_ROOT` | `docs/sdd/` |
| `TRACKER` | `github` |
| `DOC_RULES` | Deliverables (README, ADRs, `docs/incidents/`, threat model, gate output) in English; Portuguese questions/answers quoted verbatim. |

## Run, check, migrate

- **Install:** none for the stack (Docker images build on `up`). The eval suite and gate use the Python 3.12 standard library only.
- **Start (production):** `cp .env.example .env && docker compose up -d --build --wait`
- **Start (development, content captured in traces):** `APP_ENV=development docker compose up -d --wait app`
- **Reset to initial state:** `docker compose down -v` (schema is `CREATE TABLE IF NOT EXISTS`; schema changes need a clean volume). provider-fake and hr-fake: `POST /admin/reset`.
- **Stop:** `docker compose down -v`
- **Health:** `curl -s localhost:8000/health`
- **Gates:**
  - **suite** — `python3 evals/run.py` — writes a JSON report per run under `evals/reports/`
  - **gate** — `python3 evals/gate.py` — exit 0 only when no baseline-pass item regressed, every incident/attack item passes and no evaluator errored
  - **compile** — `python3 -m compileall -q app/assistant evals` — sources compile
- **Schema:** `app/assistant/db.py` (`SCHEMA`); migration = `docker compose down -v && docker compose up -d --build --wait` on ephemeral volumes only.
- **Ports:** 8000 edge, 8090 provider-fake, 8091 hr-fake, 5432 postgres, 16686 Jaeger UI/API, 4318 Collector OTLP HTTP (once F03 lands).

## Hard constraints

- Never modify `provider-fake/`, `hr-fake/`, `edge/`, `incidents/`, `app/knowledge_base/`.
- Never change the `/ask` / `/admin/documents` contract or the `origin` values.
- Never regenerate `evals/baselines/v1-baseline.json` on `main`; never edit the original 11 lines of `evals/golden.jsonl`.
