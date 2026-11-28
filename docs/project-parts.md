# Project parts

The project has several parts that are easy to blur together. This note separates
them: what each part does, its status, and where it is described. The architecture
itself is in [design.md](design.md).

```mermaid
flowchart LR
    subgraph built["Built"]
        contract["Part 1: Input contract<br/>documents + known events"]
        agents["Part 2: Agent subgraphs<br/>news, filing, social"]
        ingest["Part 6: Real data collection<br/>EDGAR, Fed, news, transcripts, Reddit"]
        analytics["Part 3: Deterministic analytics<br/>stories, gap, change, coverage"]
        store["Part 4: SQLite store<br/>cache, spend, history"]
        tooling["Part 5: Quality tooling<br/>tests, CI, docs check, hook"]
    end
    subgraph planned["Planned"]
        labels["Part 7: Hand-labelled<br/>evaluation set"]
        weigh["Part 8: Weighing harness"]
        edmp["Part 9: EDMP integration"]
        etf["Part 10: ETFs and macro"]
    end
    research["Separate: research on<br/>confabulation in agent memory"]

    contract --> agents --> analytics
    store -.-> agents
    store -.-> analytics
    ingest --> contract
    labels --> agents
    analytics --> edmp --> weigh
    analytics --> etf
    research -. "motivates precautions,<br/>not evidence" .-> agents
```

## Built

| # | Part | What it does | Where |
| --- | --- | --- | --- |
| 1 | **Input contract** | One JSON document per line with two timestamps, `source_type`, explicit `symbols`, optional `event_ids` and `engagement`; known events for coverage. Strict validation. Scope: individual US stocks. | [inputs.md](inputs.md), [data-sources.md](data-sources.md), README "Input contract" |
| 2 | **Agent subgraphs** | One LangGraph subgraph per source type. Feature specialists (event, fact, crowd, relevance, integrity) run in parallel on GPT-OSS-120B and return closed labels plus checked quotes. A grouping agent sorts each stock's documents into stories. Groupings, relations and the snapshot reading are asked in both orders. | [design.md](design.md), [orchestration.md](orchestration.md), `graph.py`, `prompts.py`, `llm.py` |
| 3 | **Deterministic analytics** | Tone, credibility, flag rules, hard links and merging the two grouping answers, per-symbol features, fact-vs-perception gap, change over time, coverage (known events, capture–recapture, source breadth) and the sufficiency flag. All rules versioned. | [design.md, sections 5–7](design.md#5-deterministic-rules-rulespy-rules-4), `rules.py`, `analytics.py` |
| 4 | **SQLite store** | LLM answer cache (free, repeatable reruns), spend ledger with the $25 cap, snapshot history for multi-date backfill. | [ADR 0004](decisions/0004-sqlite-store.md), `store.py` |
| 5 | **Quality tooling** | Offline test suite (stub model and fake Bedrock client), GitHub Actions, and `scripts/check_docs.py` in CI and as a Claude Code hook. Repeated samples with agreement scores, order-effect vs noise checks, and quarantine. | README "Validate", `.claude/settings.json`, [design.md, section 8](design.md#8-models-samples-cost-and-storage) |
| 6 | **Real data collection and archive** | Ingestion only, separate from scoring: EDGAR 8-K (live and backfill), Fed statements, press conferences and minutes, Finnhub news with full text, Motley Fool transcripts, Reddit via Arctic Shift. Public text on the `archive` branch, licensed text in private S3. | [data-provenance.md](data-provenance.md), [design.md, section 9](design.md#9-real-data-collection), `collect/` |
| 7a | **Evaluation tooling** | Labelling guide, stratified sampler, agreement report. The labels themselves are still to come. | `eval/README.md`, `scripts/` |

## Planned

| # | Part | What it adds | Where |
| --- | --- | --- | --- |
| 2b | **Fed and transcript subgraphs** | Agents for FOMC text (stance, focus, guidance; a macro snapshot) and earnings calls (management tone, Q&A pressure). Their documents are collected already. | [roadmap.md, P2](roadmap.md#proof-of-concept-stage-now) |
| 7 | **Hand-labelled evaluation set** | 100–200 labelled measurements (tooling built, see 7a), to measure per-field agreement of GPT-OSS-120B against Claude Haiku 4.5 and to tune prompts without touching returns. | [weighing.md, section 7](weighing.md#7-two-feedback-loops-kept-separate) |
| 8 | **Weighing harness** | Decides how much each feature matters, using a model trained on point-in-time features in a nested walk-forward loop, with a lockbox, a trial log and fixed baselines. Probably lives in an upgraded EDMP. | [weighing.md](weighing.md) |
| 9 | **EDMP integration** | A versioned table, loader and training view for agent snapshots: first as a PoC connection, for real use once the feature set is validated. | [roadmap.md, P4](roadmap.md#proof-of-concept-stage-now), [ADR 0006](decisions/0006-defer-edmp-integration.md) |
| 10 | **ETFs and macro** | ETF snapshots from constituents using point-in-time holdings and clusters. Macro sentiment beyond the Fed subgraph (2b) as a separate feature family. | [later-etfs-and-macro.md](later-etfs-and-macro.md) |

## Separate: the confabulation research

The research question is whether an agent's invented reason, once stored in memory,
steers its later choices. It is a **separate project with its own pre-registered
design**, and it is not yet tested.

- **What it changes here:** design precautions only. Agents are stateless and return
  closed labels with checked quotes, never reasons. Order-sensitive questions are asked
  both ways ([ADR 0002](decisions/0002-llms-label-code-decides.md),
  [ADR 0007](decisions/0007-ask-order-sensitive-questions-both-ways.md)). Each precaution
  is also justified on its own terms: checkable, cacheable, comparable.
- **What it must not do:** this pipeline was designed around the hypothesis, so its
  results can't count as evidence for it.
- **Possible bridge:** passing reasons to the reading agent could become a switch with
  three conditions: structured only, with reasons, and with shuffled reasons as a placebo.
  That would be an applied test with measurable outcomes, designed and reported as its
  own study.

## Boundaries that hold across all parts

- Every input and output has an availability time. Nothing uses information from after
  its cutoff.
- Measuring (what a document says) is kept separate from weighing (how much it predicts).
- No component stores model-written reasons that a later step reads.
- No predictive edge is assumed. Every addition must beat the simpler baseline out of
  sample.
