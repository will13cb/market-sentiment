# 0001. Measure with source-then-feature agent subgraphs

- **Status:** accepted
- **Date:** 2026-11-28

## Context

A single tone number per document was too thin: it can't separate what happened from how
people react, facts from rumours, or a main subject from a passing mention. Different
kinds of text also need different reading: a filing is formal and legally cautious, and a
Reddit post is sarcastic and full of slang.

## Decision

Each (document, symbol) pair is routed by `source_type` to a LangGraph subgraph for that
source: `news`, `filing` or `social`. Inside, feature specialists (`event`, `fact`,
`crowd`, `relevance`) run in parallel, each with a prompt written for that source and
feature. Filings have no `crowd` specialist. A deterministic `validate` node joins the
results into one measurement.

## Consequences

- 3–4 LLM calls per document–symbol pair instead of 1. Affordable with GPT-OSS-120B
  (ADR 0005), and the cache makes reruns free (ADR 0004).
- Each specialist has a narrow job and a small schema, so it is easier to check.
- `source_type` became a required input field.
