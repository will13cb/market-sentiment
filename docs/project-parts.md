# Project parts

The project has several parts that are easy to blur together. This note separates
them: what each part does, its status, and where it is described. The architecture
itself is in [design.md](design.md).

```mermaid
flowchart LR
    subgraph built["Built"]
        ingest["Part 6: Real data collection<br/>EDGAR, Fed, news, transcripts, Reddit"]
        contract["Part 1: Input contract<br/>documents + known events"]
        agents["Part 2: Measurement subgraphs<br/>news, filing, social, transcript, Fed"]
        analytics["Part 3: Deterministic analytics<br/>stories, gaps, change, coverage"]
        store["Part 4: SQLite store<br/>cache, spend, history"]
        tooling["Part 5: Quality tooling<br/>tests, CI, docs check, hook"]
        events["Part 11: Event agents<br/>tool use, verifier, critic loop"]
        edmp["Part 9: EDMP connection<br/>Fed + ETF rollup loaded"]
        check["Part 7: Label check<br/>Opus 4.5 + owner's verdicts"]
    end
    subgraph planned["Planned"]
        more["More years of data<br/>(continuous collection)"]
        weigh["Part 8: Weighing harness<br/>and EDMP backtest"]
        etf["Part 10: Proper ETF rollup<br/>point-in-time holdings"]
    end
    research["Separate: research on<br/>confabulation in agent memory"]

    ingest --> contract --> agents --> analytics
    store -.-> agents
    store -.-> analytics
    analytics --> events
    analytics & events --> edmp
    check -. "accuracy per field" .-> agents
    more --> weigh
    edmp --> weigh
    edmp --> etf
    research -. "motivates precautions,<br/>not evidence" .-> agents
```

## Built

| # | Part | What it does | Where |
| --- | --- | --- | --- |
| 1 | **Input contract** | One JSON document per line with two timestamps, `source_type`, explicit `symbols`, optional `event_ids` and `engagement`; known events for coverage. Strict validation. A later copy of a document ID supersedes the earlier one (append-only corrections). | [inputs.md](inputs.md), [data-sources.md](data-sources.md), [cli.md](cli.md#input-contract) |
| 2 | **Measurement subgraphs** | One LangGraph subgraph per source: news, news summaries, filings, social, call prepared remarks, call Q&A, and the Fed (stance, focus, guidance; a macro snapshot). Feature specialists run in parallel on GPT-OSS-120B and return closed labels plus checked quotes. A grouping agent sorts each stock's documents into stories. Order-sensitive questions are asked in both orders. | [design.md](design.md), [orchestration.md](orchestration.md), `graph.py`, `prompts.py`, `llm.py` |
| 3 | **Deterministic analytics** | Story- and source-weighted tone, within-source gaps, fact-vs-perception gap, change over time, coverage (known events, capture–recapture, source breadth, vendor counts) and the sufficiency flag. All rules versioned. | [design.md, sections 5–7](design.md#5-deterministic-rules-rulespy-rules-5), `rules.py`, `analytics.py` |
| 4 | **SQLite store** | LLM answer cache (free, repeatable reruns), spend ledger with the $25 cap, snapshot history for multi-date backfill. | [ADR 0004](decisions/0004-sqlite-store.md), `store.py` |
| 5 | **Quality tooling** | Offline test suite (stub model and fake Bedrock client), GitHub Actions, `scripts/check_docs.py` in CI and as a hook, local traces, repeated samples with agreement scores, order checks, quarantine. | [cli.md](cli.md#validate), `.claude/settings.json`, [design.md, section 8](design.md#8-models-samples-cost-and-storage) |
| 6 | **Real data collection and archive** | Ingestion only, separate from scoring: EDGAR 8-K (live and backfill; `edgar-refetch` repairs viewer placeholders), Fed text, Finnhub news with full text, earnings-call transcripts, Reddit via Arctic Shift. Public text on the `archive` branch, licensed text in private S3. | [data-provenance.md](data-provenance.md), [design.md, section 9](design.md#9-real-data-collection), `collect/` |
| 7 | **Label check** | A stronger model (Claude Opus 4.5) relabels a 60-pair sample with the same prompts; the owner judges the disagreements. Direction, stance, claim status and Fed stance are usable; management guidance and Q&A skepticism are not yet. Labelling guide, sampler and agreement report for more hand labels. | [label-check.md](label-check.md), `scripts/label_check.py`, `eval/README.md` |
| 9 | **EDMP connection** | Tables, opt-in views, a loader that never creates assets, and an equal-weighted ETF rollup (XLK, XLE, XLF, XLV, QQQ, SPY). Loaded into a real EDMP build: the Fed features on all 15 ETFs, ETF tone on six. | [edmp-inputs.md](edmp-inputs.md), [ADR 0017](decisions/0017-edmp-connection.md), `edmp.py`, `etf.py`, `sql/` |
| 11 | **Event agents** | Tool-using agents on top of a scoring run: an analyst researches and classifies a story against a taxonomy, a verifier checks its numbers against filings and transcripts, a critic sends it back (at most twice); a steward proposes taxonomy changes that only a person can approve. | [ADR 0022](decisions/0022-event-intelligence-agent-layer.md), `agents/` |

## Planned

| # | Part | What it adds | Where |
| --- | --- | --- | --- |
| — | **More years of data** | Continuous collection over years, so the EDMP backtest has rows to learn from (now 49 cutoffs over five months). | [roadmap.md](roadmap.md) |
| 8 | **Weighing harness and backtest** | How much each feature matters, in EDMP's walk-forward loop with a lockbox, a trial log and fixed baselines. | [weighing.md](weighing.md) |
| 10 | **Proper ETF rollup** | Point-in-time holdings and weights instead of the fixed equal-weighted map; clusters; macro beyond the Fed. | [later-etfs-and-macro.md](later-etfs-and-macro.md) |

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
