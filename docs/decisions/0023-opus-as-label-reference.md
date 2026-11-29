# 0023. Claude Opus 4.5 as the label-quality reference

- **Status:** accepted (choice by the project owner); amends 0005
- **Date:** 2026-11-29

## Context

ADR 0005 named Claude Haiku 4.5 as the quality reference for GPT-OSS-120B's labels. When
the label check was run, a reference had to be clearly stronger than the model it checks,
so that its disagreements are worth an owner's time. Haiku 4.5 is a small model; Sonnet
4.5 is refused on this account as a legacy model; Opus 4.5 is enabled.

## Decision

- The quality reference is **Claude Opus 4.5** (`us.anthropic.claude-opus-4-5-20251101-v1:0`,
  about $5 / $25 per million tokens), with the workflow's own prompts and schemas, one
  sample at temperature 0 (`scripts/label_check.py`).
- A reference is not ground truth. The owner adjudicates every disagreement, and the
  verdicts are the hand labels ([label-check.md](../label-check.md)).
- GPT-OSS-120B stays the measurement model (ADR 0005 unchanged on that).

## Consequences

- About $3 for a 60-pair check (200 labels), against well under $1 with Haiku.
- Opus adds keys of its own to JSON answers; for the check only, unknown keys are dropped
  before validation. The workflow's schemas stay strict.
