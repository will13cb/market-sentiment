# 0011. Story linking: code proposes, the LLM decides, code clusters

- **Status:** superseded by [0012](0012-grouping-agent-and-integrity-specialist.md) (originally amended 0002)
- **Date:** 2026-11-28

## Context

ADR 0002 made story linking pure code: shared event IDs, identical or similar text, or the
same event type within 24 hours. But "are these two texts about the same story?" is
reading comprehension, not arithmetic. The rules merged unrelated documents that merely
shared a type (two analyst notes on one day) and missed paraphrases of the same story with
different wording. The `relate` agent saw story members only after linking was decided,
so it could flag a bad merge but not fix it.

## Decision

1. **Code links** documents that share an event ID or have identical text. These are facts.
2. **Code proposes** candidate pairs: same symbol, within `LINK_CANDIDATE_HOURS`, same event
   type or trigram Jaccard ≥ `LINK_CANDIDATE_JACCARD`, at most `LINK_MAX_CANDIDATES` per
   symbol (most similar first).
3. **The same-story agent** answers yes or no for each candidate, asked twice with the texts
   swapped. A pair is linked only if both answers are yes. Disagreement means not linked,
   recorded as `same_story: null`.
4. **Code clusters** confirmed links into stories (union-find) and writes every decision to
   `links.jsonl`.

The principle in ADR 0002 is refined, not reversed: LLMs do the reading (labels, and yes/no
reading questions); code does everything that combines documents (counting, averaging,
subtracting, thresholds, clustering).

## Consequences

- Two extra calls per candidate pair. Stories now reflect a reading judgement, and every
  link is auditable.
- Pairs that code never proposes are never linked, so the candidate filters are
  uncalibrated assumptions, like the sufficiency thresholds.
- `RULES_VERSION` became `rules-2` and `PROMPT_VERSION` became `agents-v2`, so snapshots and
  cache entries from before this change are not compared with new ones.
