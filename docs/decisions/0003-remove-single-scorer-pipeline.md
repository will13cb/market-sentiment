# 0003. Remove the single-scorer pipeline

- **Status:** accepted
- **Date:** 2026-11-28

## Context

The first version scored each document with one number (VADER offline, or OpenAI or
Bedrock), averaged per symbol, and loaded the result into EDMP. The multi-agent design
replaces it.

## Decision

Delete it entirely, as the project owner chose: the old graph, scorers, VADER, the EDMP
loader, its SQL and its tests. The offline keyword stub remains for tests only; it is not
a measurement model.

## Consequences

- One codebase, one input contract, one output format.
- **There is no free offline baseline any more.** The weighing loop's equal-weight baseline
  will be built from the agent features (`tone_mean`), and the price-only baseline from EDMP.
- Old EDMP tables created by the previous SQL stay in any existing warehouse until dropped
  by hand.
