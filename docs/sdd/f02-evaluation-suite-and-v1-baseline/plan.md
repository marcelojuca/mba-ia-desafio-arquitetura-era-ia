# Implementation Plan: Evaluation Suite and v1 Baseline

## Table of Contents

- [Prerequisites](#prerequisites)
- [Stage 1: Suite engine](#stage-1-suite-engine)
- [Stage 2: Items](#stage-2-items)
- [Stage 3: Baseline and tag](#stage-3-baseline-and-tag)

## Prerequisites

- Python 3.12 (standard library only), Docker Compose v2, free ports 8000, 8090, 8091, 5432, 16686.
- Received `app/` unchanged; F01 incident documents present.

[Back to Table of Contents](#table-of-contents)

## Stage 1: Suite engine

Repo: mba-ia-desafio-arquitetura-era-ia

**1. Suite library** - Build the shared library with the HTTP client, error classification, step executors, expectation evaluators and report builder described in the spec vocabularies.

**2. Runner CLI** - Add the one-command runner that resets the simulated services, runs the four item sets in the fixed order, prints one line per item and writes the timestamped report; ignore the reports directory in git.

**3. Unit tests** - Cover the expectation evaluators and error classification with canned responses, plus the golden-file integrity check.

[Back to Table of Contents](#table-of-contents)

## Stage 2: Items

Repo: mba-ia-desafio-arquitetura-era-ia

**4. Non-regression and incident items** - Write the non-regression and incident item files from the spec catalog, using the F01 reproductions, with cleanup steps restoring every changed document and HR state.

**5. Attack baseline** - Write the four INC-05 attack items with the evaluator script's document content and questions.

**6. Documentation** - Extend the evals README with formats, vocabularies and commands, and fill each incident document's Covered by section with its item ids.

[Back to Table of Contents](#table-of-contents)

## Stage 3: Baseline and tag

Repo: mba-ia-desafio-arquitetura-era-ia

**7. Baseline report** - Run the suite on a clean stack of the received app, confirm a second clean run gives the same statuses, and version the report as the v1 baseline.

**8. Tag** - Create the v1-baseline annotated tag on the commit that adds the baseline, after confirming the app tree equals the base repository.

[Back to Table of Contents](#table-of-contents)
