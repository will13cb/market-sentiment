# Proof-of-concept report

**What this is:** the multi-agent system run end to end on a small real corpus, from
collection to an EDMP training view, on 2026-11-28. **What it is not:** evidence of
predictive value. Every document is replay data (fetched later for past windows), and no
label has been checked against human judgement yet. The step-by-step trace of one real
example is in [pipeline-walkthrough.md](pipeline-walkthrough.md). The numbers below come
from `python scripts/poc_summary.py data/runs/poc`.

## Setup

| | |
| --- | --- |
| Stocks | AAPL, MSFT, NVDA, AMZN, GOOGL, META, TSLA, JPM, XOM, UNH |
| Windows | 2 earnings windows per stock (−2 to +5 days around each results 8-K), 4 FOMC meetings (Jun 17, Jul 29, Sep 16, Oct 28) |
| Cutoffs | 49 daily cutoffs at 16:00 New York time, from 2026-06-18 to 2026-11-20, each with a 168-hour window |
| Model | GPT-OSS-120B on Bedrock, 3 samples per question, temperature 0 |
| Versions | prompts `agents-v4`, rules `rules-5`, snapshots `agents-4` and `macro-1` |
| Cost and time | **$4.87** for the full run, about 80 minutes at concurrency 32 (the store's total, with earlier checks, is $5.49 of the $25 cap) |

## Corpus

Where each source comes from: [data-provenance.md](data-provenance.md).

| Source | Collected | Measured (document, stock) pairs |
| --- | --- | --- |
| SEC 8-K and EX-99 | 66 documents | 52 filings |
| Finnhub news | 344 articles (165 full text, 179 headline + summary after cleaning) | 277 |
| Earnings calls | 22 calls (20 Motley Fool, 2 from company IR files), 222 sections | 84 prepared, 115 Q&A |
| Federal Reserve | 58 sections (statements, press conferences, minutes) | 54 Fed measurements |
| Reddit | not collected (optional collector, not run) | 0 |

Not every collected document is measured: only documents inside some cutoff's 168-hour
window count.

## Findings

### 1. The agents are consistent, not yet shown to be correct

- **84% of the 6,000 labels were unanimous** across the 3 samples. Nearly all the rest
  split 2–1.
- Least stable fields: Fed guidance certainty (33% split), claim status (29%), Fed stance
  (26%), Q&A skepticism (24%), hedging (23%).
- These are judgement calls, where the hand-labelled set (roadmap 1.3) matters most.

### 2. Order checks catch real instability

| Question | Stable | Noise | Order effect |
| --- | --- | --- | --- |
| Story grouping | 45 | 55 | 6 |
| Document relations | 938 | 38 | 10 |
| Snapshot reading | 98 | 25 | 0 |

- **Groupings:** large groupings are the weak point. The two document orders often
  disagreed, and the system then kept documents apart unless both orders put them
  together.
- **Withheld readings:** 25 readings were withheld because the orders disagreed. GOOGL and
  TSLA had no reading in their richest snapshots.
- **Failures:** 4 groupings of 20+ documents failed outright: the model didn't list every
  ID exactly once. They fell back to one story per document and were quarantined.

### 3. Quarantine works, and shows where quotes break

- **31 steps were quarantined** out of about 2,500 specialist questions. 27 of them were
  quotes the model didn't copy exactly.
- **One cause was in the collector:** in Fed press-conference PDFs, the running page header
  and "Page n of m" footer sat in the middle of sentences, so a quote across a page break
  couldn't match. The collector now strips them. The text archived for this run still has
  them.
- **A cut-off reply** at the 2,048-token limit used to quarantine the Oct 28 statement. It
  is now retried with twice the room.

### 4. Free news data is noisy, and the agents make the noise measurable

Of 277 news measurements:

| Relevance | Count | Share |
| --- | --- | --- |
| Primary | 94 | 34% |
| Secondary | 57 | 21% |
| Passing mention | 95 | 34% |
| Roundup | 27 | 10% |
| Peer story | 4 | 1% |

- **45% is off target for the stock it was tagged with.** Finnhub tags every ticker a
  story mentions. Per stock, `off_target_news_share` ranged from 23% (XOM) to 54% (TSLA)
  in each stock's richest snapshot. Off-target documents are counted and not scored.
- **54% of articles are headline + summary only:** paywalls, script-loaded pages and
  teasers. The text cleaner turned 28 teaser pages ("Continue Reading" plus an unrelated
  article) from "full" into "summary".
- **40 articles (14%) were flagged `promotion_spam`**, usually promotional page text inside
  an article ("Test your thesis with our free DCF calculator"). They stay scored but
  flagged, by design: a false spam flag must not delete data. 1 article was excluded for
  prompt injection.

### 5. Earnings calls: a ceiling effect and a useful split

- **Management tone is a ceiling.** It was `confident` in nearly every prepared-remarks
  section, for every company. Prepared remarks are promotional by design, so this label
  carries little information. A finer scale, or a comparison with the same company's
  previous call, would be needed.
- **Q&A pressure varies.** In each stock's richest snapshot it ranged from 0.36 (XOM) to
  0.67 (AAPL), and the topics differ: AAPL costs and margins, JPM costs and growth, META
  growth and AI. This is the more informative transcript feature.
- **Facts read more positive than perception.** Splitting prepared remarks (can be
  factual) from Q&A (perception) helps make the fact-vs-perception gap mostly negative:
  confirmed numbers are more positive than the framing around them. AAPL −0.45, AMZN
  −0.49, GOOGL −0.78, NVDA −0.42. META (+0.19) and MSFT (+0.04) are the exceptions.

### 6. The Fed branch: the statement vs press-conference gap is the clearest signal

| Meeting | Statement | Press conference | Gap | Guidance |
| --- | --- | --- | --- | --- |
| Jun 17 | +0.67 | +0.33 | −0.33 | mostly unclear |
| Jul 29 | 0.00 | +0.43 | +0.43 | holding / unclear |
| Sep 16 | +0.67 | +0.67 | 0.00 | tightening |
| Oct 28 | 0.00 | +0.67 | +0.67 | holding |

Stance is +1 hawkish to −1 dovish, times the stated size.

- In July and October the Chair sounded clearly more hawkish than the Committee's written
  statement.
- **`stance_balance` is section-weighted.** A press conference has 5–6 sections and a
  statement one, so the Chair dominates the overall balance; the per-kind numbers and
  the gap are the better lens.
- Minutes released inside a window are measured too, and appear in `stance_balance`.

### 7. EDMP: the path works; the universe doesn't match yet

- **The loader refused all 10 stocks by name.** EDMP's universe is 15 ETFs, and the loader
  never creates assets.
- **The Fed snapshots loaded** (20 rows, with `--macro-only`) and that version was pinned.
- In a local copy of EDMP's real schema, `analytics.v_training_dataset_with_sentiment`
  attached, for SPY and TLT on Oct 28 and 29, the Fed snapshot available at 16:00 New York
  time: stance +0.57, gap +0.67, replay share 1.0. EDMP's own price features were
  placeholder rows here, because its price ingestion needs network access this
  environment doesn't have.

## After the audit: run 7 (rules-6, snapshots agents-5)

An external audit questioned several feature definitions
([ADR 0020](decisions/0020-feature-definitions-summary-rule-timing.md)) and grouping
([design.md section 6](design.md#6-stories-relations-and-coverage)). The same corpus was
rescored with the fixes (`data/runs/poc-v2`, the same 49 cutoffs, $0.81: nearly every
specialist answer was cached).

| | Run 6 | Run 7 |
| --- | --- | --- |
| Groupings that failed | 6 | **0** |
| Groupings stable in both orders | 45 of 106 (42%) | **67 of 112 (60%)** |
| Order effects in grouping | 6 | 3 |
| Average items the grouping agent sorts | 14.2 documents | **6.9 units** (hard-linked documents collapsed) |
| Quarantined steps | 31 | 25 (none in grouping) |

What the new definitions show, in each stock's richest snapshot:

- **Story weighting changes the picture.** UNH's tone is −0.06 when each story counts
  once, against +0.48 when its earnings call's sections each count as a document.
- **Analysts are less positive than management.** `call_prepared_qa_gap`, Q&A tone minus
  prepared-remarks tone within the same call, is negative for most stocks: AAPL −0.77,
  JPM −0.67, XOM −0.60, GOOGL −0.53, UNH −0.46. Unlike the cross-source
  fact-vs-perception gap, this comparison is within one source.
- **Attention comes from the vendor's list now.** Finnhub listed 117–241 items per stock in
  each 7-day window, about 15 times what was collected, so `news_available_count`
  replaces counts that measured the collection cap.
- **Summaries no longer move tone.** 2–6 summary-only articles per richest snapshot are
  counted for events and relevance only.
- **No later-edit flags.** No dated update or correction marker appears in this corpus.

## Limits

- **Replay data only.** `replay_share` is 1.0 everywhere. This demonstrates the system; it
  is not a backtest.
- **Few checked labels.** Consistency (84% unanimous) is not accuracy. A label check on 60
  pairs against Claude Opus 4.5, with the owner's verdicts, is in
  [label-check.md](label-check.md): direction, stance, claim status and Fed stance hold up;
  management guidance and Q&A skepticism don't yet.
- **Small and uneven:** 10 stocks, 2 seasons, about 15 news items per window, no Reddit.
  Several thresholds and label scales are uncalibrated assumptions.
- **Section by section:** each call or Fed section is read on its own (6,000 characters), so
  an answer split across sections is judged in pieces.
- **Model knowledge:** an LLM may know what happened after these 2026 events; it is told
  not to use outside knowledge, but that can't be verified.

## What would make it stronger

1. **Hand labels** for about 150 of these documents (`eval/`): the first accuracy number.
2. **Reddit** via the forum collector: fills `retail_news_gap` and the social side.
3. **A finer management-tone scale,** or a comparison with the previous call, to get past
   the ceiling.
4. **The 10 stocks added to EDMP's universe,** so stock snapshots join its training rows.
5. **Daily live collection,** so future snapshots have honest first-seen times.
