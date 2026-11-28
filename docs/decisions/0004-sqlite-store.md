# 0004. SQLite store for cache, spend ledger and history

- **Status:** accepted
- **Date:** 2026-11-28

## Context

LLM calls cost money and vary between runs. Change over time needs earlier snapshots. The
$10 budget has to hold across runs, not per run.

## Decision

One local SQLite file (`--store`, default `data/store.sqlite`, git-ignored) holds:
- **llm_cache**: every reply, keyed by model, prompt, prompt version and attempt number.
  A retry after an invalid answer is a new call, and a rerun replays the same sequence.
- **spend**: tokens and USD per call. The budget check reserves a worst-case cost before
  each call, so parallel calls can't jointly overshoot.
- **snapshots**: history, read back like for like (same model, window, rules and prompts)
  and strictly before the new cutoff.

## Consequences

- Reruns are free and reproducible: the second live run cost $0.00.
- Multi-date backfill works in one command, oldest cutoff first.
- Deleting the store resets the cache, the history and the budget ledger together.
