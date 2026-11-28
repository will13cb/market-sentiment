# Project parts

The project has several parts that are easy to blur together. This note separates
them: what each part does, its status, and where it is described.

```mermaid
flowchart LR
    subgraph built["Built"]
        contract["Part 1: Input contract<br/>documents JSONL"]
        pipeline["Part 2: LangGraph pipeline<br/>prepare, score, aggregate"]
        scorers["Part 3: Scorers<br/>VADER, OpenAI, Bedrock"]
        edmp["Part 4: EDMP adapter<br/>SQL table, view, loader"]
        tooling["Part 5: Quality tooling<br/>tests, CI, docs check, hook"]
    end
    subgraph planned["Planned"]
        runtime["Part 6: Cache, backfill,<br/>concurrent scoring"]
        extract["Part 7: Structured extraction<br/>and optional judge"]
        weigh["Part 8: Weighing harness"]
        etf["Part 9: ETFs and macro"]
    end
    research["Separate: research on<br/>confabulation in agent memory"]

    contract --> pipeline
    scorers --> pipeline
    pipeline --> edmp
    pipeline --> runtime
    pipeline --> extract
    extract --> weigh
    edmp --> weigh
    pipeline --> etf
    research -. "motivates precautions,<br/>not evidence" .-> extract
```

## Built

| # | Part | What it does | Where |
| --- | --- | --- | --- |
| 1 | **Input contract** | One JSON document per line, with two timestamps, explicit `symbols` and optional `event_ids`. Strict validation. Scope: individual US stocks. | [inputs.md](inputs.md), [data-sources.md](data-sources.md), README "Input contract" |
| 2 | **LangGraph pipeline** | Fixed graph `prepare → score → aggregate`. Point-in-time window, deduplication, per-symbol statistics, missing coverage kept as missing. No I/O and no memory. | [orchestration.md](orchestration.md), `src/market_sentiment/graph.py` |
| 3 | **Scorers** | Stateless, one call per document–symbol pair, returning a single validated number. VADER offline by default. OpenAI and Bedrock (Kimi, Claude, GPT-OSS) optional. Errors stop the run. | README "AWS Bedrock", `src/market_sentiment/scorers.py` |
| 4 | **EDMP adapter** | `analytics.sentiment_features` table, opt-in `analytics.v_training_dataset_sentiment` view, and a transactional CSV loader that never creates assets. | README "Connect to EDMP", `sql/`, `src/market_sentiment/edmp.py` |
| 5 | **Quality tooling** | Pytest suite (stubbed APIs and an optional PostgreSQL run), GitHub Actions, and `scripts/check_docs.py`, which runs in CI and as a Claude Code hook. | README "Validate", `.claude/settings.json` |

## Planned

| # | Part | What it adds | Where |
| --- | --- | --- | --- |
| 6 | **Cache, backfill, concurrency** | SQLite score cache keyed by scorer, symbol and text hash. Multiple `as_of` cutoffs per run, each pair scored once. Bounded parallel scoring with unchanged output order. | Not yet written up in docs |
| 7 | **Structured extraction and optional judge** | Subagents return checkable fields (`event_type`, `magnitude`, a `quote`) instead of prose. An optional per-snapshot judge that is stateless, versioned, and must pass an order-invariance test. | [weighing.md](weighing.md) |
| 8 | **Weighing harness** | Decides how much each kind of news matters, using a model trained on point-in-time features. Tuned in a nested walk-forward loop with a lockbox, a trial log and fixed baselines, and judged by IC, cost-adjusted returns and stability. Probably lives in an upgraded EDMP. | [weighing.md](weighing.md) |
| 9 | **ETFs and macro** | ETF scores from constituents using point-in-time holdings and clusters. Macro sentiment as a separate feature family. | [later-etfs-and-macro.md](later-etfs-and-macro.md) |

## Separate: the confabulation research

The research question is whether an agent's invented reason, once stored in memory,
steers its later choices. It is a **separate project with its own pre-registered
design**, and it is not yet tested.

- **What it changes here:** design precautions only. Scorers stay stateless and
  return numbers, and subagents pass checkable fields rather than reasons (see
  [inputs.md, rule 2](inputs.md#5-rules-that-keep-the-features-honest)). Each
  precaution is also justified on its own terms: checkable, cacheable, comparable.
- **What it must not do:** this pipeline was designed around the hypothesis, so its
  results can't count as evidence for it.
- **Possible bridge:** once a judge exists (part 7), passing reasons upward could
  become a switch with three conditions: structured only, with reasons, and with
  shuffled reasons as a placebo. That would be an applied test with measurable
  outcomes, designed and reported as its own study.

## Boundaries that hold across all parts

- Every input and output has an availability time. Nothing uses information from
  after its cutoff.
- Measuring (what a document says) is kept separate from weighing (how much it
  predicts).
- No component stores model-written reasons that a later step reads.
- No predictive edge is assumed. Every addition must beat the simpler baseline out
  of sample on EDMP's folds.
