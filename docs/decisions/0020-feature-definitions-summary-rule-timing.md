# 0020. Narrative only from full text; story- and source-weighted tone; Q&A timing

- **Status:** accepted (choices by the project owner, after an external audit); rules
  `rules-6`, snapshots `agents-5` and `macro-2`
- **Date:** 2026-11-28

## Context

The audit found that several features measured how the data was collected more than
what it said:

- **`tone_mean` was document-weighted,** so an earnings call split into 11 sections
  outvoted the news and filings.
- **`fact_perception_gap` compared different sources.** "Factual" meant filings and
  prepared remarks, which are promotional by design, so the gap was negative almost
  everywhere.
- **Attention features mostly measured the 15-per-window collection cap.**
- **Fed `stance_balance` was section-weighted,** so the press conference dominated.
- **Headline + summary documents were scored for narrative,** though a two-sentence summary
  can't carry framing.
- **Timing:** re-fetched pages may carry later edits, and transcript Q&A was stamped at
  the start of the call.

## Decision

- **Narrative only from full text.** `text_kind="summary"` news is routed to
  `news_summary` and gets only the `event` and `relevance` specialists. It counts for event
  types, relevance, stories and coverage. It is excluded from every tone feature: story
  tone, per-source tone, factual and perceived tone, and the reading's numbers.
  `rules.scores_tone` holds the rule.
  - **Evidence:** the context-sensitivity experiment ([context-sensitivity.md](../context-sensitivity.md),
    165 articles). Summary labels match the full-text direction only 63% of the time
    (κ 0.48), and the misses mostly drain sentiment to neutral rather than reversing it.
- **Tone:** `tone_mean` is the mean of story tones, each story once.
  `tone_mean_documents` keeps the old definition, and `source_tone` gives the mean per
  source (news, filing, call_prepared, call_qa, social).
- **Gaps within one source:** `news_fact_framing_gap` (news framing minus news facts) and
  `call_prepared_qa_gap` (Q&A minus prepared remarks). `fact_perception_gap` stays,
  documented as dependent on the source mix.
- **Attention from the vendor's list:**
  - `market-sentiment-collect news --index-only` records every vendor item's ID and time
    per window, with no text;
  - snapshots report `news_available_count` from that index;
  - the sample-based changes are documented as sample-limited.
- **Fed:** `stance_balance` is the mean of the per-kind means.
  `stance_balance_sections` keeps the section-weighted value.
- **Timing:**
  - **Q&A sections** are available `QA_OFFSET_MINUTES` (30) after the call start; prepared
    remarks at the start. The rule `rules.available_at` applies at read time, so archived
    sections need no recollection. Calls are spoken live, so the content is public as it is
    said; the later posting of a transcript only matters for the replay text itself.
  - **Possible later edits:** a page with an update or correction marker dated after
    publication is flagged `possible_later_edit` and kept out of tone. This is a partial
    guard: undated edits can't be detected.

## Consequences

- Snapshots before `agents-5` and `rules-6` are not compared with new ones (history is
  like for like).
- Fewer calls: summaries, 54% of news, need 2 specialists instead of 5.
- Features that could only show the source mix are kept for audit but are no longer
  presented as signals.
