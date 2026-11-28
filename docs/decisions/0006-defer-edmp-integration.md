# 0006. Defer EDMP integration; write files only

- **Status:** accepted
- **Date:** 2026-11-28

## Context

The snapshot feature set is new and will change as it is validated. Every change to a
warehouse schema means migrations and reloads.

## Decision

For now the pipeline writes JSONL files (`measurements`, `stories`, `relations`,
`snapshots`) and keeps history in the local store. The EDMP table, loader and training
view come once the feature set is stable.

## Consequences

- No schema churn in the warehouse while the features are being validated.
- EDMP can't train on these features until the integration is built.
- The previous EDMP sentiment table is removed from this repo (ADR 0003).
