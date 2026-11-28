# Implementation Plan: Knowledge Consistency

## Table of Contents

- [Prerequisites](#prerequisites)
- [Stage 1: Index follows documents](#stage-1-index-follows-documents)
- [Stage 2: Derived answers follow documents](#stage-2-derived-answers-follow-documents)

## Prerequisites

- F04 merged (scoped caches); clean volume for schema changes.

[Back to Table of Contents](#table-of-contents)

## Stage 1: Index follows documents

Repo: mba-ia-desafio-arquitetura-era-ia

**1. Orphan removal** - Make reindex remove chunks of documents that no longer exist and report them in the summary.

**2. Atomic publish and delete** - Embed before writing and apply document, chunk and cache changes of a publish or delete in one transaction, returning the spec's error when embedding fails.

[Back to Table of Contents](#table-of-contents)

## Stage 2: Derived answers follow documents

Repo: mba-ia-desafio-arquitetura-era-ia

**3. Knowledge version** - Compute the tenant knowledge version and add it to the cache scope and both cache tables.

**4. Purge** - Remove the tenant's cached rows of other versions whenever its documents change, and record the behavior in the changelog.

[Back to Table of Contents](#table-of-contents)
