# 0009. Accept near-verbatim quotes

- **Status:** accepted
- **Date:** 2026-11-28

## Context

In the first live run GPT-OSS-120B quoted text with small slips: a dropped "the" or
"analyst", or an inserted "…". The strict substring check rejected all three attempts and
stopped the run.

## Decision

- The prompt asks for a short span (5–20 words) without "…".
- The check accepts an exact match after normalising case, whitespace and curly quotes; or
  fragments joined by "…" that each appear in order; or a span with word-level similarity
  ≥ 0.9 to a passage of similar length (`QUOTE_SIMILARITY`).

## Consequences

- The rerun completed with no quote failures.
- Invented or reordered quotes are still rejected (covered by tests).
- A quote is evidence the label came from the text, not proof the label is right.
