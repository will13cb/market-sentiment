# 0013. Repeated samples, temperature 0, and order effect vs noise

- **Status:** accepted (refines 0007)
- **Date:** 2026-11-28

## Context

Live run 2 showed labels changing between fresh runs of the same prompt. The both-orders
checks (ADR 0007) asked each order once, so a disagreement could be an order effect or plain
sampling noise, and nothing could tell them apart. That matters twice: for trusting the
features, and for the owner's research question about order and position effects.

## Decision

1. **Ask every question `--samples` times (default 3)** and keep the majority answer (ties go
   to the earliest sample). Each measurement records `agreement`: for each label, the share of
   samples that gave the majority answer.
2. **Classify every both-orders question** using the samples within each order:
   `stable` (the orders' majorities agree), `order_effect` (they disagree while each order's
   samples were unanimous), `noise` (they disagree and the samples disagreed too), or
   `undetermined` (one sample per order). Only `stable` answers are used. This applies to
   groupings, relations and readings.
3. **Default temperature 0** (`--temperature`). A probe on GPT-OSS-120B (5 samples, 3
   documents × 2 specialists) found it is accepted, and that whole answers agreed 29 times
   out of 30 instead of 24 at the default.
4. The sample number and temperature are part of the cache key and of the model name used to
   compare snapshot history, so differently sampled runs never mix.

## Consequences

- Three times the calls: a two-day synthetic run costs about $0.10 instead of $0.03.
- Live run 4: 92% of labels were unanimous across 3 samples, and `magnitude` split most. **No
  disagreement between orders was classified as an order effect**: all were noise. On this
  small synthetic set, earlier "order-unstable" results were sampling noise.
- Temperature 0 makes answers consistent, not correct: ambiguous cases ("hype" vs "optimism")
  get the same answer every time. Correctness is measured against the hand-labelled set.
- "Unanimous within each order" is a strict test for an order effect. With 3 samples a small
  effect mixed with noise is classified as noise, so the classification is conservative.
