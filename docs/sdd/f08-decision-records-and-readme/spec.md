# Spec: F08. Decision Records and README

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

**What:** One ADR per decision in `docs/adr/`, the completion of each `docs/incidents/INC-0N.md` (Fix → ADR link, Covered by → item ids), and a new `README.md` with the six required sections and the two CI run links.

**Why:** A decision that is not written becomes an opinion at the next discussion; one written without evidence is decoration. Every ADR's Evidence block must be reproducible through the edge, `/admin/calls` or Jaeger.

**Scope:**

**Included:** ADRs 0001–0006 (minimum set) plus 0007 for the Collector service; incident file completion; README replacement (exercise link kept). Input contracts: F01 incident files, F02 item ids, F07 gate rules and run links.

**Excluded:** code changes.

[Back to Table of Contents](#table-of-contents)

## 2. Architecture Impact

Documentation only: `docs/adr/`, `docs/incidents/`, `README.md`.

```mermaid
graph TD
    I["docs/incidents/INC-0N.md"] -->|"Fix"| A["docs/adr/000N-*.md"]
    I -->|"Covered by"| E["evals item ids"]
    A -->|"Evidence"| E
    R["README.md"] --> I
    R --> A
    R --> CI["GitHub Actions runs"]
```

[Back to Table of Contents](#table-of-contents)

## 3. Technical Decisions

### ADR set

| File | Title | Level | Incidents | Proving items |
|---|---|---|---|---|
| `0001-scope-answer-cache-by-tenant-and-skip-personal-answers.md` | Scope the answer cache by tenant and knowledge version; never cache personal answers | solução | INC-01, INC-02 | `inc01-*`, `inc02-*`, `nr-cache-same-tenant` |
| `0002-version-derived-state-by-tenant-knowledge.md` | Remove orphan chunks and version cached answers by tenant knowledge | solução | INC-03 | `inc03-*` |
| `0003-put-static-instructions-first-in-the-prompt.md` | Keep the static manual as the prompt prefix; date and time after it | software | INC-04 | `inc04-provider-prefix-cache` |
| `0004-stop-hostile-content-at-publication-and-output.md` | Reject hostile documents at publication and guard model output | solução | INC-05 | `inc05-attack-*`, `inc05-output-guard-blocks-credential-answer`, `nr-legit-document` |
| `0005-capture-content-by-environment-and-redact-in-the-collector.md` | Capture content only in development; redact CPF and salary in the Collector | corporativa | INC-06 | `inc06-*` |
| `0006-gate-on-paired-comparison-with-the-baseline.md` | Gate on a per-item paired comparison with the v1 baseline | corporativa | all | gate output on main / v1 / app stopped |
| `0007-add-an-opentelemetry-collector-service.md` | Add the otel-collector service between app and Jaeger | solução | INC-06 | `inc06-collector-redacts` |

Each ADR follows `docs/adr/0000-template.md`: Status (aceita), Date, `Nível:` line, Context (incident facts with numbers: e.g. INC-04 US$ 1,59 → 5,43/day, `cached_tokens` 0 vs ≥ 1024), Options considered (≥ 2), Decision, Consequences, Evidence (commands with expected output).

### README sections

| Section | Content |
|---|---|
| Overview | 1–2 paragraphs |
| How to run | production, development (`APP_ENV=development docker compose up -d --wait app` and back), suite, gate; clean-volume note |
| Incidents | one link + one line per INC |
| Observability | span table per stage with attributes; capture policy; redaction in the Collector (patterns) and minimization in the app |
| Gate and CI | rules, exit codes, report format, link to a passing `main` run and to the failing revert-PR run |
| Decision map | ADR, level, one-line summary |

[Back to Table of Contents](#table-of-contents)

## 4. Component Overview

| File Path | New/Modified | Purpose | Key Responsibilities |
|---|---|---|---|
| `docs/adr/0001…0007-*.md` | New | ADRs | per table above |
| `docs/incidents/INC-0N.md` | Modified | Incidents | Fix → ADR link; Covered by → item ids |
| `README.md` | Modified | Delivery README | sections above; exercise link kept |

[Back to Table of Contents](#table-of-contents)

## 5. API Contracts

None.

[Back to Table of Contents](#table-of-contents)

## 6. Data Model

None. Migration command: none.

[Back to Table of Contents](#table-of-contents)

## 7. Testing Strategy

| Check | Description | Assertions |
|---|---|---|
| link check | every relative link in README, ADRs and incident files resolves | no broken path |
| evidence replay | run each ADR's Evidence commands on a clean stack | outputs as stated |
| clean bring-up | `docker compose down -v && cp .env.example .env && docker compose up -d --build --wait && curl -s localhost:8000/health` | 200 |

[Back to Table of Contents](#table-of-contents)

## Assumptions

- ADR levels as in the table: telemetry policy and gate rules are `corporativa` (apply to other AI systems/teams); cache, invalidation, defense and Collector are `solução`; prompt layout is `software`. Confidence: high.
- CI run links come from `gh run list` after F07 lands. Confidence: high.

[Back to Table of Contents](#table-of-contents)
