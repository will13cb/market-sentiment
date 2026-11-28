# 0002. LLMs label, code decides

- **Status:** accepted, amended by [0011](0011-llm-judged-story-linking.md) and [0012](0012-grouping-agent-and-integrity-specialist.md) (stories and integrity are LLM decisions)
- **Date:** 2026-11-28

## Context

LLM outputs are hard to validate, change with the model, and can carry hindsight. Stored
model reasons might also steer later decisions. That is an open research question, so
the design takes precautions without assuming it is true.

## Decision

- LLMs only choose labels from closed lists and return a quote from the text. Schemas
  reject extra fields, so no rationale is stored or passed on.
- Everything else is deterministic, versioned code: tone, credibility, story linking,
  statistics, the fact-vs-perception split, change over time, coverage, sufficiency,
  injection flags (`rules.py`, `analytics.py`).
- The one aggregate LLM step (the reading) sees only numbers and labels, never text.

## Consequences

- Every rule is visible, testable and versioned (`RULES_VERSION`).
- Some nuance is lost by forcing labels. That is the price of being able to check outputs.
- The weighing of features is left to a model trained on outcomes (`docs/weighing.md`).
