# Implementation Plan: Truthful Answer Cache

## Table of Contents

- [Prerequisites](#prerequisites)
- [Stage 1: Scoped caches](#stage-1-scoped-caches)
- [Stage 2: Personal policy and prompt layout](#stage-2-personal-policy-and-prompt-layout)

## Prerequisites

- F03 merged (stage spans, Collector); F02 suite available.
- Schema changes require a clean volume.

[Back to Table of Contents](#table-of-contents)

## Stage 1: Scoped caches

Repo: mba-ia-desafio-arquitetura-era-ia

**1. Cache schema** - Add the tenant column to both answer cache tables with the index from the spec.

**2. Cache scope** - Introduce the cache scope and make every exact and semantic read and write go through it, filtering semantic lookups by tenant.

[Back to Table of Contents](#table-of-contents)

## Stage 2: Personal policy and prompt layout

Repo: mba-ia-desafio-arquitetura-era-ia

**3. Personal bypass** - Decide personal questions before any cache access, skip both caches for them, and map HR failures to the error in the spec, keeping the stage spans on every path.

**4. Stable prefix** - Reorder the messages so the static manual comes first and the current date and time follow it, keeping the date on every call.

**5. Changelog** - Record the cache scope, personal policy and prompt layout in the app changelog.

[Back to Table of Contents](#table-of-contents)
