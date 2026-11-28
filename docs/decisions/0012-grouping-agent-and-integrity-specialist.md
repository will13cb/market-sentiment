# 0012. Grouping agent for stories; integrity specialist

- **Status:** accepted (supersedes 0011; amends 0010)
- **Date:** 2026-11-28

## Context

The project owner asked for code only where code is *better*. Three steps failed that test:

1. **Which pairs get judged (ADR 0011).** A code filter (same event-type label, or word-trigram
   overlap) decided which pairs the same-story agent was allowed to see. It missed "Azure +34%…
   loading up on MSFT": the event label differed and short paraphrases share no trigrams. So
   code was deciding a reading question by not asking it.
2. **Merging stories.** Union-find over pairwise links glues two stories together through any
   document that touches both.
3. **Injection detection (ADR 0010).** A regex list catches only obvious wording.

## Decision

1. **A grouping agent sorts each stock's documents into stories.** It sees every scored
   document in the window, with known same-story pairs (shared event ID, identical text) as
   constraints. A document touching several stories goes with the main one. It is asked in two
   document orders. Answers are validated (every document exactly once, known pairs together),
   and where the two orders disagree, documents stay together only if both answers put them
   together. This replaces the candidate filter and union-find, and costs 2 calls per stock
   instead of up to 2 per pair.
2. **Cost guard only above 25 documents per stock** (`GROUP_MAX_DOCUMENTS`): documents are split
   into blocks sharing a distinctive token, and each block is grouped. This limits cost; it never
   decides what counts as a story below the limit.
3. **An integrity specialist** in the news and social subgraphs labels `manipulation` (none,
   instructions_to_ai, promotion_spam). A document is flagged if the regex **or** the agent fires.
   Only `prompt_injection` excludes a document (`EXCLUDING_FLAGS`). A spam flag is counted
   (`promotion_flagged_count`) but the document stays scored.

Code keeps facts (event IDs, identical text), arithmetic, statistics, fixed guards and cost
limits.

## Consequences

- In live run 3 the MSFT post missed by ADR 0011 was grouped with the Azure story. The bridging
  NVDA post was kept apart when the two orders disagreed.
- The integrity agent first flagged a plain hype post as spam. The prompt now says an author's
  own opinion, hype and emojis are `none`. Because spam doesn't exclude, a false flag can't
  delete crowd data.
- A document belongs to one story only, so a secondary link is lost.
- Versions moved to `agents-v3`, `rules-3` and snapshot schema `agents-2` (new field
  `promotion_flagged_count`).
