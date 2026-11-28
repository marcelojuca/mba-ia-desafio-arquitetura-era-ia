# Implementation Plan: Paired Quality Gate and CI

## Table of Contents

- [Prerequisites](#prerequisites)
- [Stage 1: Gate](#stage-1-gate)
- [Stage 2: CI](#stage-2-ci)

## Prerequisites

- F02–F06 merged; `evals/baselines/v1-baseline.json` and tag `v1-baseline` present.
- GitHub Actions enabled on the fork.

[Back to Table of Contents](#table-of-contents)

## Stage 1: Gate

Repo: mba-ia-desafio-arquitetura-era-ia

**1. Gate CLI** - Implement the paired comparison against the baseline with the spec's rules, output and exit codes, reusing the suite library to run the items.

**2. Baseline protection** - Make the runner refuse to write into the baselines folder and document the gate in the evals README.

**3. Gate unit tests** - Cover the rule matrix with synthetic reports.

[Back to Table of Contents](#table-of-contents)

## Stage 2: CI

Repo: mba-ia-desafio-arquitetura-era-ia

**4. Workflow** - Add the workflow that brings the stack up and runs the gate on every push and pull request, uploading the report and printing logs on failure.

**5. Red run demonstration** - Prepare the branch that reverts the INC-01 cache-scope fix so its pull request shows the gate rejecting it.

[Back to Table of Contents](#table-of-contents)
