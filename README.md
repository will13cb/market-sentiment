# Market sentiment agents

An AI agent system that reads what news, SEC filings, earnings calls, Fed statements and
Reddit say about US stocks, turns it into checked, point-in-time features, and feeds them
to [EDMP](https://github.com/will13cb/edmp_engine), a market-probability engine. Built with
LangGraph on Amazon Bedrock (GPT-OSS-120B).

It is a **proof of concept** on a small real corpus (10 large caps, 2 earnings seasons, 4
FOMC meetings), built to show a well-designed agent system on real data. It is not a claim
of trading edge.

## What it does

- **Measures.** A LangGraph workflow fans each document out to small LLM specialists (what
  happened, how factual, crowd emotion, relevance, management tone, Q&A pressure, Fed
  stance), groups documents into stories, and builds one snapshot per stock and cutoff:
  tone by story and source, fact vs perception, change over time, and how much of the
  picture it covers. A fixed graph, no tools, by design: an instrument must be checkable
  and repeatable ([ADR 0019](docs/decisions/0019-workflow-not-autonomous-agents.md)).
- **Investigates.** Tool-using agents research each story in the archive, check its numbers
  against SEC filings and call transcripts, and revise under a critic; a steward proposes
  new event classes that only a person can approve
  ([ADR 0022](docs/decisions/0022-event-intelligence-agent-layer.md)).
- **Feeds EDMP.** The features load into EDMP's PostgreSQL warehouse, joined to its training
  rows at the time they were available.

```mermaid
flowchart LR
    subgraph collect["Ingestion: market-sentiment-collect (no LLM)"]
        sec["SEC EDGAR<br/>8-K + EX-99"]
        fedsrc["Fed: statements,<br/>press conferences, minutes"]
        news["Finnhub news"]
        calls["Earnings-call<br/>transcripts"]
        reddit["Reddit (optional)"]
    end
    sec & fedsrc --> pub[("archive branch<br/>public text")]
    news & calls & reddit --> s3[("private S3<br/>licensed text")]
    pub & s3 --> pull["archive pull<br/>latest copy per document"]
    pull --> wf["Measurement workflow (LangGraph)<br/>7 subgraphs of feature specialists,<br/>grouping, relations, reading"]
    store[("SQLite: answer cache,<br/>spend cap, history")] -.-> wf
    wf --> snaps["Snapshots per stock<br/>and for the Fed, per cutoff"]
    snaps --> ev["Event agents (tool use)<br/>analyst, verifier, critic loop;<br/>taxonomy steward + human approval"]
    snaps & ev --> load["market-sentiment-load-edmp<br/>+ ETF rollup (etf_map.json)"]
    load --> edmp[("EDMP PostgreSQL<br/>v_training_dataset_with_etf_sentiment")]
    wf -. "sample" .-> check["Label check<br/>Opus 4.5 + owner's verdicts"]
```

## Results so far

- **Full real corpus scored:** 49 cutoffs, 10 stocks and the Fed, for about $5, with every
  answer cached so reruns are free ([poc-report.md](docs/poc-report.md)).
- **Labels checked:** 60 real documents relabelled by Claude Opus 4.5 and the disagreements
  judged by the owner. Direction (0.87), author stance (0.95), claim status (0.91) and Fed
  stance (0.90) hold up; management guidance (0.56) and Q&A skepticism (0.40) don't yet
  ([label-check.md](docs/label-check.md)). The check also caught 28 filings stored as a
  viewer placeholder page; they were re-collected and rescored.
- **Loaded into EDMP:** Fed features on all 15 of its ETFs and stock sentiment rolled up to
  six of them, in a real EDMP build ([edmp-inputs.md](docs/edmp-inputs.md)).
- **An experiment on context:** the same articles from headline, summary, lead and full text;
  labels drain toward neutral as text shrinks, and the model's confidence doesn't warn
  ([context-sensitivity.md](docs/context-sensitivity.md)).

## EDMP inputs

[EDMP](https://github.com/will13cb/edmp_engine) predicts next-day moves for 15 ETFs (SPY,
QQQ, sector funds, bonds, gold, the dollar) from prices since 2018. This project adds text
features beside its price features, without changing EDMP:

| Feature family | Joins | Examples |
| --- | --- | --- |
| **Fed** (statements, press conferences, minutes) | all 15 ETFs, by date | hawkish/dovish balance, statement vs press-conference gap, guidance certainty |
| **ETF rollup** of the stock snapshots | XLK, XLE, XLF, XLV, QQQ, SPY | tone, fact-perception gap, management tone, Q&A pressure, coverage share |
| **Per stock** and **event features** | each stock, once EDMP lists it | tone by source, claims supported by filings, events per class |

- **Point in time.** A row for a trading day gets the latest snapshot available at 16:00
  New York, of one pinned model, prompt and rules version, and no older than its window.
- **Missing is not zero.** No news means a null feature and a coverage count, never a
  neutral 0.
- **Opt in.** Everything lands in separate tables and one view,
  `analytics.v_training_dataset_with_etf_sentiment`; EDMP's own pipeline is untouched, and
  the loader never creates assets.
- **Stated simplifications.** The ETF map is fixed and equal-weighted (XLK ← AAPL, MSFT,
  NVDA, and so on), not point-in-time holdings. The corpus covers five months, so the EDMP
  backtest waits for more years of data.

Details: [docs/edmp-inputs.md](docs/edmp-inputs.md).

## Try it in 2 minutes (no API key)

Python 3.11+. No AWS key, no access to the private data, no cost:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
market-sentiment --stub --input examples/documents.jsonl --events examples/events.jsonl \
  --symbols AAPL MSFT NVDA --as-of 2026-11-09T23:00:00Z 2026-11-10T23:00:00Z
```

It prints one line per cutoff and writes nine files per cutoff under `data/runs/`:

```text
2026-11-09T23:00:00+00:00: 14 measurements, 0 Fed measurements, 10 stories, 3 snapshots, 0 quarantined -> data/runs/20261109T230000Z
2026-11-10T23:00:00+00:00: 7 measurements, 0 Fed measurements, 5 stories, 3 snapshots, 0 quarantined -> data/runs/20261110T230000Z
```

Part of AAPL's snapshot at the second cutoff (`snapshots.jsonl`):

```json
{"symbol": "AAPL", "as_of": "2026-11-10T23:00:00Z", "document_count": 3, "story_count": 3,
 "tone_mean": -0.333333, "source_tone": {"news": 0.0, "social": -1.0},
 "tone_change": 0.083334, "event_type_counts": {"earnings": 1, "guidance": 1, "product": 1},
 "coverage": {"sufficient": false, "insufficient_reasons": ["source_breadth 0.42 < 0.5"]}}
```

`--stub` swaps the LLM for a keyword heuristic, so the whole LangGraph graph runs offline
in seconds with the same output every time. It shows that **the system works** (routing,
fan-out, the point-in-time window, validation, the rules, the snapshots), and the tests and
CI run on it. It says nothing about whether **the labels are right**: that is the live model
plus the [label check](docs/label-check.md). The examples are synthetic, because the real
corpus holds licensed text ([examples/README.md](examples/README.md)). With
[uv](https://docs.astral.sh/uv/): `uv sync --locked --extra dev`, then prefix with `uv run`.

## Run it on real data

```bash
market-sentiment-collect fed --meetings 4                                  # ingest (no LLM)
market-sentiment-archive pull --out data/archive                           # bring the archives here
market-sentiment --input data/archive/*/*/documents*.jsonl --symbols AAPL XOM \
  --as-of 2026-11-06T21:00:00Z --window-hours 168 --out-dir data/runs/demo  # measure (Bedrock)
market-sentiment-events run --run-dir data/runs/demo --input data/archive/*/*/documents*.jsonl --symbols AAPL
market-sentiment-load-edmp --run-dir data/runs/demo --apply-schema --no-stocks --pin   # into EDMP
```

Every command, option, file format and output: **[docs/cli.md](docs/cli.md)**. Where the
data comes from and how it is timestamped: [docs/data-provenance.md](docs/data-provenance.md).

## Design principles

- **LLMs label, code decides.** Agents return closed labels with quotes that code checks
  against the text; every number and rule that turns labels into features is plain code
  ([ADR 0002](docs/decisions/0002-llms-label-code-decides.md)).
- **Nothing from the future.** A document counts from when it was available, and every
  feature carries the time it was computed.
- **Repeatable and capped.** Each question is asked 3 times at temperature 0; answers are
  cached, spend is capped, and model, prompt and rules versions travel with every row.
- **Missing is not neutral.** Little coverage gives an explicit flag, not a made-up zero.
- **Licensed text stays private.** News and transcripts live in a private bucket; only
  public-domain SEC and Fed text is in the `archive` branch.

## Docs

| Start with | |
| --- | --- |
| [design.md](docs/design.md) | The living design document and the [decision records](docs/decisions/README.md) |
| [orchestration.md](docs/orchestration.md) | How the workflow works, stage by stage, and how to follow one story through every agent and rule |
| [pipeline-walkthrough.md](docs/pipeline-walkthrough.md) | One real example through every step, from collection to an EDMP row |
| [poc-report.md](docs/poc-report.md) | Results of the full real-corpus run |
| [label-check.md](docs/label-check.md) | Are the labels right: a stronger model and the owner's verdicts |
| [edmp-inputs.md](docs/edmp-inputs.md) | What goes into EDMP and how |
| [cli.md](docs/cli.md) | Command reference |
| [roadmap.md](docs/roadmap.md) | What's next |
| [docs/README.md](docs/README.md) | All docs |

## Development

```bash
pip install -e '.[dev]'
ruff check . && python scripts/check_docs.py && pytest -q
```

Tests run offline with the stub and a fake Bedrock client; no test calls a paid API.
`scripts/check_docs.py` fails CI when the docs drift from the code (CLI flags, fields,
rules, versions, graph nodes); see [docs/cli.md](docs/cli.md#validate).
