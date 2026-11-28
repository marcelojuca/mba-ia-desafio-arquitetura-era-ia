# Implementation Plan: Observability Pipeline

## Table of Contents

- [Prerequisites](#prerequisites)
- [Stage 1: Collector in the middle](#stage-1-collector-in-the-middle)
- [Stage 2: Stage spans and capture policy](#stage-2-stage-spans-and-capture-policy)

## Prerequisites

- F02 merged: suite with `inc06-*` items and tag `v1-baseline` available locally.
- Docker Compose v2; port 4318 free in addition to the existing ones.

[Back to Table of Contents](#table-of-contents)

## Stage 1: Collector in the middle

Repo: mba-ia-desafio-arquitetura-era-ia

**1. Collector config** - Create the Collector configuration with the OTLP receiver, the redaction transform for CPF, salary lines and large amounts, batching and the export to Jaeger, as in the spec.

**2. Compose wiring** - Add the Collector service, route the app's exporter to it, make the environment switch configurable with production as default, and document the default in the env example.

[Back to Table of Contents](#table-of-contents)

## Stage 2: Stage spans and capture policy

Repo: mba-ia-desafio-arquitetura-era-ia

**3. Telemetry helpers** - Extend the telemetry module with the capture decision and the stage span helper.

**4. Ask flow instrumentation** - Wrap each step of the ask flow in its stage span, set the root attributes from the spec table and drop the identity, prompt and answer attributes outside development.

**5. Model call span** - Emit the chat span with the GenAI request and usage attributes, and the messages only in development.

**6. Prompt minimization and changelog** - Remove CPF and salary from the employee context sent to the model and record the telemetry policy in the changelog.

[Back to Table of Contents](#table-of-contents)
