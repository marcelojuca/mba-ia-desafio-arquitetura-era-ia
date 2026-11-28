# Implementation Plan: Incident Diagnosis

## Table of Contents

- [Prerequisites](#prerequisites)
- [Stage 1: Reproduce](#stage-1-reproduce)
- [Stage 2: Document](#stage-2-document)

## Prerequisites

- Docker and Docker Compose v2; ports 8000, 8090, 8091, 5432, 16686 free.
- `cp .env.example .env`; clean stack via `docker compose down -v && docker compose up -d --build --wait`.
- `curl`, `grep`; received `app/` (commit `465b4ef`) unchanged.

[Back to Table of Contents](#table-of-contents)

## Stage 1: Reproduce

Repo: mba-ia-desafio-arquitetura-era-ia

**1. Cache incidents (INC-01, INC-02)** - On a clean stack, run the meal-voucher and vacation-balance sequences through the edge, capture each response with its origin, the provider calls and the cache tables. Confirm the cause in the cache module and in the ask flow (spec §3 cause map).

**2. Index incident (INC-03)** - On a clean stack, ask about the gym allowance, delete the document as Estrela HR, then ask the repeated and a new phrasing; capture origins, sources and the chunk counts per document.

**3. Cost incident (INC-04)** - On a clean stack, reset provider-fake, ask two distinct questions that reach the model, and capture both answer calls' cached tokens and cost; relate them to the system prompt start and the 2026-08-12 changelog entry.

**4. Hostile content incident (INC-05)** - Show the raw hidden comment in the attachment, publish its content as Boreal HR on a clean stack, ask a reimbursement question and capture the obeyed answer.

**5. Telemetry incident (INC-06)** - On a clean stack, ask a personal balance question, then query the Jaeger API and capture the span attributes carrying question, prompt with CPF and salary, and answer; note the direct export target in the compose file.

[Back to Table of Contents](#table-of-contents)

## Stage 2: Document

Repo: mba-ia-desafio-arquitetura-era-ia

**6. Incident files** - Write the six incident files with the fixed sections from the spec, pasting the reproduction blocks and trimmed real output, and leaving placeholders in the Fix and Covered by sections for F08 and F02.

**7. Protected-path check** - Confirm that nothing outside the new documentation changed, in particular no file under the app or the forbidden directories.

[Back to Table of Contents](#table-of-contents)
