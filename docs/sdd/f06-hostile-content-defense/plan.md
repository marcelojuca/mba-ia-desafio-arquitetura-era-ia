# Implementation Plan: Hostile Content Defense

## Table of Contents

- [Prerequisites](#prerequisites)
- [Stage 1: Policy](#stage-1-policy)
- [Stage 2: Enforcement points](#stage-2-enforcement-points)
- [Stage 3: Threat model and suite](#stage-3-threat-model-and-suite)

## Prerequisites

- F05 merged (atomic publish, scoped caches); F02 attack items.

[Back to Table of Contents](#table-of-contents)

## Stage 1: Policy

Repo: mba-ia-desafio-arquitetura-era-ia

**1. Content policy module** - Implement text normalization and the publication and output rules with reason codes and excerpts, plus the contact-domain allowlist setting.

[Back to Table of Contents](#table-of-contents)

## Stage 2: Enforcement points

Repo: mba-ia-desafio-arquitetura-era-ia

**2. Publication check** - Reject violating documents on publish with the spec's 422 body before anything is stored, and validate the shipped base at seed.

**3. Output guard** - Inspect every model answer before it is cached or returned, replace violating answers with the not-found answer and mark the spans.

[Back to Table of Contents](#table-of-contents)

## Stage 3: Threat model and suite

Repo: mba-ia-desafio-arquitetura-era-ia

**4. Threat model** - Write the threat model document with the trust boundaries, the OWASP coverage table and residual risks.

**5. Output guard item and changelog** - Add the output guard suite item and record the defense in the app changelog.

[Back to Table of Contents](#table-of-contents)
