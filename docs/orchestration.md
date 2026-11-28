# LangGraph orchestration

The pipeline is a LangGraph `StateGraph` built in
[`src/market_sentiment/graph.py`](../src/market_sentiment/graph.py). It is a **fixed,
linear graph**: no branching, no loops, no agent memory. Each node is a plain function
that reads keys from a shared state dictionary and returns new keys.

## Compiled graph

This is what LangGraph itself compiles. Regenerate it with:

```bash
python -c "from market_sentiment import build_graph; from market_sentiment.scorers import VaderScorer; print(build_graph(VaderScorer()).get_graph().draw_mermaid())"
```

```mermaid
graph TD;
    __start__([START]):::first
    prepare(prepare)
    score(score)
    aggregate(aggregate)
    __end__([END]):::last
    __start__ --> prepare;
    prepare --> score;
    score --> aggregate;
    aggregate --> __end__;
    classDef default fill:#f2f0ff,line-height:1.2
    classDef first fill-opacity:0
    classDef last fill:#bfb6fc
```

## End-to-end view

The graph does no input or output itself. The CLI (`cli.py`) reads the JSONL,
picks a scorer, runs the graph and writes the files. The scorer is injected into
`build_graph(scorer)` and called once per document–symbol pair.

```mermaid
flowchart TB
    subgraph caller["CLI: cli.py"]
        docs[/"documents.jsonl"/]
        params[/"as_of, window_hours, symbols"/]
    end

    subgraph pipeline["LangGraph graph.py, no I/O"]
        prepare["<b>prepare</b><br/>validate each document<br/>deduplicate by document_id<br/>window filter on available_at<br/>normalise symbols"]
        score["<b>score</b><br/>one call per (document, symbol) pair"]
        aggregate["<b>aggregate</b><br/>per symbol: mean, std,<br/>positive/negative share, count"]
        prepare -- "state: eligible, symbols" --> score
        score -- "state: scored" --> aggregate
    end

    subgraph scorers["Injected scorer, stateless"]
        vader["VADER<br/>default, offline"]
        openai["OpenAI"]
        bedrock["Bedrock<br/>Kimi, Claude, GPT-OSS"]
    end

    docs --> prepare
    params --> prepare
    score <-. "text + symbol in,<br/>score in [-1, 1] out" .-> scorers

    aggregate -- "state: features" --> csv[/"features.csv"/]
    score -- "state: scored" --> evidence[/"evidence.jsonl"/]
    csv --> loader["edmp.py loader"]
    loader --> table[("analytics.sentiment_features")]
    table --> view["analytics.v_training_dataset_sentiment"]
```

## What each node reads and writes

| Node | Reads from state | Writes to state | Fails the run when |
| --- | --- | --- | --- |
| `prepare` | `documents`, `as_of`, `window_hours`, `symbols` | `eligible` (sorted by ID), `symbols` (uppercased, sorted) | `as_of` has no timezone, the window is not positive, there are no symbols, a document is invalid, or one ID has conflicting content |
| `score` | `eligible`, `symbols` | `scored`: one `ScoredDocument` per pair | the scorer raises, or returns a score outside [-1, 1] |
| `aggregate` | `scored`, `symbols`, `as_of`, `window_hours` | `features`: one `FeatureRow` per requested symbol | a row breaks the `FeatureRow` rules (for example statistics without coverage) |

The CLI writes `features.csv` from `features` and `evidence.jsonl` from `scored`.

## Why a fixed graph rather than agents

- **No memory between calls.** Each scorer call sees one text and one symbol, and returns
  only a number (`Sentiment` allows a single `score` field). No rationale is stored or
  passed on, so an earlier output has no channel to influence a later one.
- **Deterministic order.** Documents and symbols are sorted before scoring, so the same
  inputs give the same evidence and feature order.
- **Errors stop the run.** There is no retry-with-another-agent and no neutral fallback.
  A failure surfaces instead of becoming a fake observation.

See [inputs.md, section 5](inputs.md#5-rules-that-keep-the-features-honest) for the
reasoning behind these rules.
