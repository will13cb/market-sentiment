# 0007. Ask order-sensitive questions in both orders

- **Status:** accepted, refined by [0013](0013-repeated-samples-and-temperature.md) (samples per order, order effect vs noise)
- **Date:** 2026-11-28

## Context

LLM choices can depend on which option comes first: the project owner's research pilot
found position-driven choices in 8–58% of near-equivalent pairs, depending on the model.
Two steps here present several items together: story relations (two documents) and the
snapshot reading (a list of stories).

## Decision

- Relations: ask twice with the two texts in swapped positions. If the answers disagree,
  record `uncertain`.
- Reading: ask with the stories in sorted and in reverse order. If the direction or
  confidence differs, withhold the reading and set `reading_order_stable` to false.
- Specialists see one document at a time, so they have no order to be sensitive to.

## Consequences

- Twice the calls for these steps (still a small share of the total).
- Order-driven answers are visible instead of silently stored. In the first live run, one
  of three day-1 readings (NVDA) was withheld.
