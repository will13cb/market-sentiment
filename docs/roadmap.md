# Roadmap

**Living plan, written 2026-11-28, last updated 2026-11-29 (proof-of-concept stage).** What to do next, in order, and why. Update it as phases
finish; record the decisions it leads to in [decisions/](decisions/README.md). The current
system is described in [design.md](design.md).

## Where we are

**2026-11-29: simplified to the core path.** The measurement workflow feeds EDMP: the Fed
features on all 15 ETFs and an equal-weighted ETF rollup of the stock features, loaded into
a real EDMP build ([edmp-inputs.md](edmp-inputs.md)). A label check against Claude Opus 4.5,
adjudicated by the owner, shows which labels are usable ([label-check.md](label-check.md));
it also found 28 filings stored as the EDGAR viewer's placeholder page, now re-collected and
rescored. The event agents (ADR 0022) are frozen as built. **Next:**
1. Fix the two unreliable labels: management guidance and Q&A skepticism (prompts).
2. Collect continuously, then over more years, so the EDMP backtest has data.
3. The backtest in EDMP, with the sentiment view as an opt-in feature set.

**Current stage: the proof of concept is done; acting on the external audit.** The goal
is to show a well-designed multi-agent workflow on real multi-source text, not to find
alpha. The full real corpus was scored (49 cutoffs, 10 stocks + FED, $4.87) and written
up in [poc-report.md](poc-report.md) and [pipeline-walkthrough.md](pipeline-walkthrough.md).
The audit's findings and the round that answers them are under "Audit round" below.

**Progress:**

- **1.1 repeated samples and 1.2 temperature: done.** In live run 4, 92% of labels were
  unanimous across 3 samples at temperature 0, and order-check disagreements were all noise,
  not order effects ([ADR 0013](decisions/0013-repeated-samples-and-temperature.md)).
- **2.1–2.5 real data: collected** ([data-provenance.md](data-provenance.md),
  [ADR 0015](decisions/0015-edgar-collector-and-archive.md),
  [ADR 0016](decisions/0016-replay-data-and-storage-split.md)): windows for 10 stocks × 2
  earnings seasons and 4 FOMC meetings; 58 filing documents, 58 Fed sections, 299 news
  articles (168 with full text), 20 earnings-call transcripts. Reddit (Arctic Shift) is
  built but not run.
- **3.2 error policy: decided**, quarantine ([ADR 0014](decisions/0014-quarantine-policy.md)).
- **1.3 hand labels:** the guide and sampler are ready in `eval/`; the real corpus can now
  be sampled, and labelling is yours.

Labels are consistent (84% unanimous on real text), and consistency isn't correctness. The
first check against judgement is done: 60 pairs against Claude Opus 4.5, with the owner's
verdicts on every disagreement ([label-check.md](label-check.md)). A larger hand-labelled
set (1.3) is still open.

## Audit round (now)

An external audit found the engineering strong and named what holds it back. This round
fixes everything that doesn't need hand labels:

| Finding | Fix |
| --- | --- |
| "Agents" are single-call classifiers in a fixed workflow | Say so plainly ([ADR 0019](decisions/0019-workflow-not-autonomous-agents.md)) |
| Tone is document-weighted (11 call sections dominate); the fact-perception gap measures source mix; attention measures the collection cap; Fed balance is section-weighted | Story- and source-weighted tone, within-source gaps, vendor counts for attention, per-kind Fed balance |
| Summary-only articles were scored for narrative | Summaries feed event detection and relevance only |
| Re-fetched pages may contain later edits; transcripts stamped at call start | A later-date check; Q&A stamped after the prepared remarks |
| Grouping is the least stable stage | Hard-linked clusters collapsed before the agent; omissions repaired |
| No tracing | A local `trace.jsonl` per cutoff and a viewer |
| Nothing shows the specialist split is worth it; how much context do agents need? | An ablation harness (needs hand labels) and a context-sensitivity experiment (headline vs summary vs lead vs full text, judged against a rerun-of-full-text noise floor; ADR 0021) |
| Stale docs | Fixed; the docs check now also compares documented CLI defaults |

## Proof-of-concept stage (now)

| Step | What | Status |
| --- | --- | --- |
| P1 | **Corpus.** Collectors, S3 archive, windows; transcript parser `fool-2`; TSLA/XOM windows fixed. | done; reruns pending (windows, transcripts, news for TSLA and XOM, edgar-backfill) |
| P2 | **Fed and transcript subgraphs.** See below ([ADR 0018](decisions/0018-fed-and-transcript-subgraphs.md)). Plus a news text cleaner (`clean-1`) and `news-reclean` for stored news. | built (offline tests); live check in P3 |
| P3 | **Real-text runs.** News re-cleaned; one window (AAPL + FED, $0.17); then the full corpus: 49 cutoffs, 10 stocks + FED, $4.87. | done |
| P4 | **EDMP connection** ([ADR 0017](decisions/0017-edmp-connection.md)). Snapshot tables, an opt-in view at 16:00 New York, a pinned version, a loader that never creates assets. EDMP holds 15 ETFs: the Fed snapshot joins every row, and an equal-weighted ETF rollup carries the stock features to six of them ([edmp-inputs.md](edmp-inputs.md)); stocks need adding in EDMP for per-stock rows. | built, tested against PostgreSQL, loaded into a real EDMP build |
| P5 | **Write-up:** [poc-report.md](poc-report.md) (results) and [pipeline-walkthrough.md](pipeline-walkthrough.md) (one real example, step by step). | done |

**P2 as built** (prompts `agents-v4`, rules `rules-5`, snapshot schema `agents-4`, ADR 0018):

- **Fed subgraph:** `policy_stance` (hawkish, dovish, neutral, mixed; magnitude; quote),
  `policy_focus` (inflation, labor, growth, financial_conditions, balance_sheet, other;
  quote), `guidance` (easing, holding, tightening, unclear; certainty; quote). Output: a
  `MacroSnapshot` for `FED` in `macro_snapshots.jsonl` (stance balance, focus mix,
  guidance, agreement, change since the previous meeting).
- **Transcript subgraph:** `event`, `fact`, `relevance`, plus `management` (tone:
  confident, cautious, defensive; guidance raised, maintained, lowered, none) for prepared
  remarks, and `qa_pressure` (analyst skepticism low, medium, high; contested topic) for
  Q&A sections.
- **Relevance labels** gain `peer` (a competitor's story) and `roundup` (market wraps).
  Finnhub tags every ticker a story mentions; the share of such documents is reported as
  a finding about the vendor's tagging, not filtered at ingestion.
- **Divergence lens:** prepared remarks count as factual; new snapshot fields
  `management_tone_counts`, `qa_pressure_mean`, `retail_news_gap` (forum tone minus news
  tone). `EXPECTED_SOURCES["earnings"]` gains `transcript`.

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
| 1.4 | **Agreement report.** A script scoring each model against the hand labels, per field: GPT-OSS-120B against Claude Opus 4.5 (done as the label check, ADR 0023). It reports agreement, cost and how often runs fail. | M | the model choice backed by numbers (an update to ADR 0005, or a new record) |
| 1.5 | **Prompt fixes from the report.** Tuned against the hand labels only, never returns, with the eval set split into tuning and held-out halves. | M | held-out agreement improves, with a new prompt version |

Cost: a few dollars at k=3 on 150 documents across three models.

### Phase 2: Real data, collected honestly (start 2.1 in parallel with Phase 1, M–L)

| Step | What | Size | Done when |
| --- | --- | --- | --- |
| 2.1 | **SEC EDGAR collector.** **Built.** 8-K and EX-99 for the stock list, "Accepted" time as `published_at`, fetch time as `observed_at`, known events from 8-K items. | M | done |
| 2.2 | **News source.** **Built:** Finnhub company news with full article text, for the PoC windows (replay). Live daily news collection is not scheduled yet. | M | done for the PoC |
| 2.3 | **Raw archive.** **Built:** append-only, public `archive` branch for SEC and Fed, private S3 for licensed text, corrections by retiring runs. | S | done |
| 2.4 | **Scheduled collection.** **Built** for EDGAR (every 2 hours on weekdays). Other sources are run on demand. | S | a week of uninterrupted collection |
| 2.5 | **Reddit.** **Built, optional:** Arctic Shift archive slices for the PoC windows (biased: deleted posts are missing). Live Reddit needs approved API access. | — | not run yet |
| 2.6 | **AFDR adapter.** Map AFDR's `raw.documents` into the input contract if it already covers the stocks. | S | optional |

### Phase 3: Operate at real volume (after 1.4 and 2.4, M)

| Step | What | Size |
| --- | --- | --- |
| 3.1 | **Scale test.** A full day for the stock list: calls, cost and wall time per stock-day, and grouping behaviour above 25 documents. | S |
| 3.2 | **Error policy.** **Decided:** quarantine the failing step and continue ([ADR 0014](decisions/0014-quarantine-policy.md)). | done |
| 3.3 | **Daily scoring.** A scheduled run after collection, writing snapshots to the store; alerts on failures and budget. | M |
| 3.4 | **Budget.** A new cap sized from 3.1 (the estimate is below). | — |

**Cost estimate**, from the live runs at about $0.0015 per measurement: a stock with about 15
documents a day costs about $0.025 per day with one sample, or about $0.075 with three.
For 20 stocks over 250 trading days that is about **$125 per year with one sample, about
$375 with three**. That's far beyond the current $25 cap, so the budget is your call.

### Phase 4: EDMP integration (after the feature set settles, M)

The PoC (P4 above) connects to EDMP early, to demonstrate the path end to end, with the
features flagged as not yet validated. Production use still waits until Phase 1 has fixed
which features are reliable ([ADR 0006](decisions/0006-defer-edmp-integration.md)).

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
    p21["2.1–2.5 collection<br/>(built)"] --> p13["1.3 hand labels"]
    p13 --> p14 --> p15["1.5 prompt fixes"]
    p14 --> p3["3 scale, error policy,<br/>daily scoring"]
    p21 --> p3
    p15 --> p4["4 EDMP integration"]
    p3 --> p4 --> p5["5 weighing harness"]
    p5 -.-> p6["6 memory-arm study<br/>(optional)"]
```

Phase 1.1–1.2 and Phase 2.1–2.4 run in parallel. Everything after needs both.

## Decisions

Made: 10 large caps (`config/universe.json`); EDGAR, Fed, Finnhub, Motley Fool
transcripts and Arctic Shift as sources; a $25 cap; 3 samples at temperature 0;
quarantine as the error policy; licensed text only in private S3.

Still needed from you:

1. **Labelling:** whether you label the evaluation set yourself, and how much time you can
   give it. It is the step everything else rests on.
2. **Live budget:** a yearly cap for daily scoring beyond the PoC, given the estimate above.
3. **Reddit:** whether to run the optional forum collector for the PoC.
