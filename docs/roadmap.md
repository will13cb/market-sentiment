# Roadmap

**Living plan, written 2026-11-28, updated the same day after phases 1.1, 1.2 and 2.1–2.4
were built.** What to do next, in order, and why. Update it as phases
finish; record the decisions it leads to in [decisions/](decisions/README.md). The current
system is described in [design.md](design.md).

## Where we are

Built and running live on GPT-OSS-120B: the multi-agent graph (source subgraphs, grouping,
relations, reading), deterministic analytics, the SQLite store, and the docs and tests.
Validated only on **20 synthetic documents**. All live runs and probes so far cost $0.23.

**Progress:**

- **1.1 repeated samples and 1.2 temperature: done.** In live run 4, 92% of labels were
  unanimous across 3 samples at temperature 0, and order-check disagreements were all noise,
  not order effects.
- **2.1 EDGAR collector, 2.3 archive and 2.4 scheduled collection: built.** Collection starts
  once the `SEC_USER_AGENT` repository variable is set. It is GitHub Actions, not a cloud
  scheduled task ([ADR 0015](decisions/0015-edgar-collector-and-archive.md)).
- **1.3 hand labels:** the guide and sampler are ready in `eval/`, waiting for archived
  filings and your labelling.
- **The error policy (3.2) is decided:** quarantine ([ADR 0014](decisions/0014-quarantine-policy.md)).
- **Proof-of-concept corpus: collectors built** ([data-provenance.md](data-provenance.md),
  [ADR 0016](decisions/0016-replay-data-and-storage-split.md)). The goal of this stage is
  to show the agent system on real multi-source text, not to find alpha. Windows (2 earnings
  seasons × 10 stocks, 4 FOMC meetings), EDGAR backfill, Fed, Finnhub news with full text,
  transcripts and Reddit, each ingested on its own; licensed text in the private S3 bucket.
  **Next:** fed and transcript subgraphs (their documents are stored but not yet scored),
  then the EDMP connection, then a scored demo run and a write-up (`docs/poc-report.md`).

What the live runs showed matters more than what got built:

- **Labels vary between fresh runs** of the same prompt (MSFT's fact-vs-perception gap moved
  from +0.22 to +1.33 between two runs).
- **The order checks use one sample per order**, so they can't tell an order effect from
  ordinary sampling noise.
- **Nothing has been checked against real text or human judgement.**

So the next work is about **trust in the measurements**, not more features.

## The one thing to start early: an honest archive

`observed_at`, the time *we* first saw a text, can only be recorded live. Re-downloaded
history never has it, and every backtest on such data is a research replay. A clean forward
period, after the model's training cutoff, is also the only evaluation free of LLM
hindsight. Both need **calendar time**, which no later work can buy back.

**So raw-document collection should start as early as possible, even before the measurement
is final.** Archived text can be re-scored later with better prompts; time not collected is
lost.

## Phases

Sizes are rough: S = a day or less, M = a few days, L = a week or more.

### Phase 1: How reliable are the labels? (now, M)

Goal: know, per field, how often GPT-OSS-120B agrees with itself and with a person.

| Step | What | Size | Done when |
| --- | --- | --- | --- |
| 1.1 | **Repeated samples.** Add a planned samples option (k per question): each question asked k times (the sample index goes into the cache key), stored with an agreement score per label; majority vote as the label. The order checks use the samples, so an order effect is tested against sampling noise. | M | k=3 on the synthetic set gives per-field self-agreement |
| 1.2 | **Temperature probe.** Test whether GPT-OSS on Bedrock accepts a lower sampling temperature, and what it does to self-agreement and cost. If it works, record it in the cache key. | S | a decision record: samples, temperature, or both |
| 1.3 | **Hand-labelled evaluation set.** About 150 real documents (filings, news, Reddit) across about 10 stocks, labelled by you for event type, direction, magnitude, claim status, sarcasm, relevance and story groups. Needs Phase 2.1 for real text. | L (mostly your labelling time) | `eval/` folder with labels and a labelling guide |
| 1.4 | **Agreement report.** A script scoring each model against the hand labels, per field: GPT-OSS-120B, Claude Haiku 4.5, Kimi K2.5. It reports agreement, cost and how often runs fail. | M | the model choice backed by numbers (an update to ADR 0005, or a new record) |
| 1.5 | **Prompt fixes from the report.** Tuned against the hand labels only, never returns, with the eval set split into tuning and held-out halves. | M | held-out agreement improves, `agents-v4` |

Cost: a few dollars at k=3 on 150 documents across three models.

### Phase 2: Real data, collected honestly (start 2.1 in parallel with Phase 1, M–L)

| Step | What | Size | Done when |
| --- | --- | --- | --- |
| 2.1 | **SEC EDGAR collector.** 8-K filings for a fixed stock list: acceptance time as `published_at`, our fetch time as `observed_at`, CIK-to-ticker mapping as of each date, and known events from 8-K items. The environment needs `sec.gov` hosts allowed and a contact User-Agent (a project address, not a personal one). | M | daily 8-K documents and `events.jsonl` for the list |
| 2.2 | **News source.** One API (Alpaca/Benzinga or Massive): check current terms, key in the environment's secrets. | M | daily news documents with tags |
| 2.3 | **Raw archive.** Append-only storage of every fetched document with `observed_at`, separate from the scoring store. It is never edited, only added to. | S | the archive grows every day |
| 2.4 | **Scheduled collection.** GitHub Actions every 2 hours on weekdays, committing to the `archive` branch (no LLM, no cost). | S | a week of uninterrupted collection |
| 2.5 | **Reddit, later.** Only with approved API access; commercial use needs a contract. Until then, social posts come from synthetic or hand-collected samples. | — | decided after access is clear |
| 2.6 | **AFDR adapter.** Map AFDR's `raw.documents` into the input contract if it already covers the stocks. | S | optional |

### Phase 3: Operate at real volume (after 1.4 and 2.4, M)

| Step | What | Size |
| --- | --- | --- |
| 3.1 | **Scale test.** A full day for the stock list: calls, cost and wall time per stock-day, and grouping behaviour above 25 documents. | S |
| 3.2 | **Error policy.** Today one bad document stops the whole run. At volume, decide between aborting and quarantining the document with a recorded reason (a decision record). | S |
| 3.3 | **Daily scoring.** A scheduled run after collection, writing snapshots to the store; alerts on failures and budget. | M |
| 3.4 | **Budget.** A new cap sized from 3.1 (the estimate is below). | — |

**Cost estimate**, from the live runs at about $0.0015 per measurement: a stock with about 15
documents a day costs about $0.025 per day with one sample, or about $0.075 with three.
For 20 stocks over 250 trading days that is about **$125 per year with one sample, about
$375 with three**. That's far beyond the current $25 cap, so the budget is your call.

### Phase 4: EDMP integration (after the feature set settles, M)

Unblocked once Phase 1 has fixed which features are reliable
([ADR 0006](decisions/0006-defer-edmp-integration.md)).

- A versioned snapshot table, loader and training view in EDMP, with features pinned to
  model, prompt and rules versions.
- Read EDMP's current evaluation code first (folds, embargo, costs), since the weighing
  harness probably extends it.

### Phase 5: Weighing harness (after Phase 4 and enough history, L)

As specified in [weighing.md](weighing.md):

- Baselines first: price-only, and equal-weight `tone_mean`.
- Nested walk-forward evaluation, a lockbox, a trial log, IC, cost-adjusted returns,
  stability across folds.
- Event-bucket features learned by EDMP's model (option A), then a tuned single score
  (option B).
- Needs months of history. Backfilling it from re-downloaded archives is a research replay,
  which is why Phase 2 starts now.

### Phase 6: Optional research bridge (your call, M)

The memory-arm study from [weighing.md, section 8](weighing.md#8-history-inputs-and-an-optional-memory-arm):
stateless, memory, and placebo-memory arms, with arms, metrics and analysis fixed before
any results are seen. Only meaningful once Phases 1 and 5 exist.

### Later

- ETFs and macro ([later-etfs-and-macro.md](later-etfs-and-macro.md)).
- Multi-story documents (a secondary story link), if the grouping data shows it matters.
- Calibrating the sufficiency and divergence thresholds against hand judgements, then outcomes.

## Order at a glance

```mermaid
flowchart LR
    p11["1.1 samples<br/>1.2 temperature"] --> p14["1.4 agreement report"]
    p21["2.1 EDGAR<br/>2.2 news<br/>2.3 archive<br/>2.4 daily collection"] --> p13["1.3 hand labels"]
    p13 --> p14 --> p15["1.5 prompt fixes"]
    p14 --> p3["3 scale, error policy,<br/>daily scoring"]
    p21 --> p3
    p15 --> p4["4 EDMP integration"]
    p3 --> p4 --> p5["5 weighing harness"]
    p5 -.-> p6["6 memory-arm study<br/>(optional)"]
```

Phase 1.1–1.2 and Phase 2.1–2.4 run in parallel. Everything after needs both.

## Decisions needed from you

1. **Stock list:** which stocks, and how many (10? 20? an index's current members, fixed
   point-in-time)?
2. **Data:** which news API, and whether to pursue Reddit access.
3. **Budget:** a yearly cap for live scoring, given the estimate above, and whether to use
   repeated samples by default.
4. **Labelling:** whether you label the evaluation set yourself, and how much time you can
   give it. It is the step everything else rests on.
5. **Error policy** at volume: abort the run, or quarantine the bad document.
