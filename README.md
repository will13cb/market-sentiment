# Market sentiment agents

A **multi-agent LangGraph workflow** that measures stock market sentiment from
timestamped news, company filings, earnings-call transcripts and Reddit-style posts, with a separate branch for Federal Reserve text. It produces, per stock and
cutoff time, a snapshot of many features: what happened, how factual it is, crowd
emotion, fact vs perception, change over time, and how much of the picture the analysed
stories cover.

**Two layers of agents.**
- **The measurement workflow** (`market-sentiment`): LangGraph orchestrates many small,
  stateless LLM specialists in a fixed graph: parallel fan-out per source and feature,
  then grouping, relation and reading steps (Anthropic's *parallelization* and
  *orchestrator-workers* patterns). These agents don't use tools or plan, by design: a
  measuring instrument has to be checkable, cacheable and comparable across runs
  ([ADR 0019](docs/decisions/0019-workflow-not-autonomous-agents.md)).
- **The event agents** (`market-sentiment-events`), on top of a scoring run: tool-using
  agents (native tool calling) that research a story in the archive, verify its numbers
  against SEC filings and call transcripts, and revise under a critic, in a LangGraph loop
  ([ADR 0022](docs/decisions/0022-event-intelligence-agent-layer.md)).

In both, **LLMs label, code decides**: closed labels, quotes checked against the text,
and code checks an agent can't talk its way past.

Current scope: **individual US stocks** plus the Fed, as a **proof of concept** on a small
real corpus (10 large caps, 2 earnings seasons, 4 FOMC meetings). It shows the agent
system end to end; it is not an alpha claim. The features load into
[EDMP Engine](https://github.com/will13cb/edmp_engine), whose 15 ETFs get the Fed features
and an ETF rollup of the stock features ([docs/edmp-inputs.md](docs/edmp-inputs.md)); the
backtest waits for more years of data.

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

Inside the measurement workflow, node by node: [docs/design.md, section 3](docs/design.md#3-architecture)
and [docs/orchestration.md](docs/orchestration.md).

- **Design:** [docs/design.md](docs/design.md), the living design document, with
  [decision records](docs/decisions/README.md)
- **One real example through every step:** [docs/pipeline-walkthrough.md](docs/pipeline-walkthrough.md)
- **Proof-of-concept results:** [docs/poc-report.md](docs/poc-report.md)
- **What goes into EDMP:** [docs/edmp-inputs.md](docs/edmp-inputs.md)
- **Are the labels right:** [docs/label-check.md](docs/label-check.md) (a stronger model and the owner's verdicts)
- **Experiment, how much text do agents need:** [docs/context-sensitivity.md](docs/context-sensitivity.md)
- **Where the data comes from:** [docs/data-provenance.md](docs/data-provenance.md)
- **What's next:** [docs/roadmap.md](docs/roadmap.md)
- **All docs:** [docs/README.md](docs/README.md)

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

**What `--stub` is for.** It replaces the LLM with a keyword heuristic, so the whole
LangGraph graph runs offline in seconds with the same output every time. That checks
whether **the system works**: routing, subgraphs and fan-out, the point-in-time window,
schema validation and quarantine, the deterministic rules, snapshots and output files. The
test suite and CI run on it. It says nothing about whether **the measurements are right**:
the heuristic is not a measurement model (that is the live model plus the
[label check](docs/label-check.md)). The examples are **synthetic**, because the real corpus
holds licensed news and transcript text that can't be in a public repository: see
[examples/README.md](examples/README.md). With [uv](https://docs.astral.sh/uv/), use
`uv sync --locked --extra dev` and prefix commands with `uv run`.

## Run live on Bedrock

The default model is **GPT-OSS-120B** (`openai.gpt-oss-120b-1:0`) through the Bedrock
Converse API ([ADR 0005](docs/decisions/0005-gpt-oss-120b-default.md)). Authenticate with
a Bedrock API key in `AWS_BEARER_TOKEN_BEDROCK`, or with standard AWS credentials. Never
commit keys. In this project's cloud environment the key is injected by the network
proxy, so set the variable to a placeholder:

```bash
AWS_BEARER_TOKEN_BEDROCK=proxy-injected market-sentiment \
  --input examples/documents.jsonl --events examples/events.jsonl \
  --symbols AAPL MSFT NVDA --as-of 2026-11-09T23:00:00Z 2026-11-10T23:00:00Z
```

By default every question is asked 3 times at temperature 0 and the majority answer is
kept, with an agreement score per label
([ADR 0013](docs/decisions/0013-repeated-samples-and-temperature.md)). A step that gives no
valid answer is quarantined and the run continues
([ADR 0014](docs/decisions/0014-quarantine-policy.md)).

The two-day synthetic run costs about $0.10 with 3 samples (about $0.03 with 1), and a rerun
is free from the cache. Spend
across all runs against one store is capped by `--budget-usd` (default $25). Any other
Bedrock model works with `--model`; give `--price-in` and `--price-out` if it isn't in the
built-in price table. The label-quality reference is Claude Opus 4.5
(`us.anthropic.claude-opus-4-5-20251101-v1:0`), used by the label check, not for scoring
([ADR 0023](docs/decisions/0023-opus-as-label-reference.md)).

## CLI options

| Option | Default | Meaning |
| --- | --- | --- |
| `--input` | required | One or more document JSONL files, e.g. `archive/documents/*.jsonl` |
| `--events` | none | One or more known-event JSONL files, for known-event coverage |
| `--news-index` | none | Vendor news index JSONL (symbol, published_at) from `market-sentiment-collect news --index-only`, for `news_available_count` |
| `--symbols` | required | Stocks to snapshot, e.g. `AAPL MSFT NVDA` |
| `--as-of` | one of these two | One or more cutoffs, ISO-8601 with timezone. Run oldest first. |
| `--as-of-file` | | A file with one cutoff per line (for backfills) |
| `--window-hours` | `24` | Lookback window `(as_of - window, as_of]` |
| `--out-dir` | `data/runs` | One subfolder per cutoff with the output files listed below |
| `--store` | `data/store.sqlite` | SQLite cache, spend ledger and snapshot history |
| `--model` | `openai.gpt-oss-120b-1:0` | Bedrock model ID |
| `--region` | `us-east-1` | Bedrock region |
| `--budget-usd` | `25` | Total spend cap across all runs on this store |
| `--price-in`, `--price-out` | built-in table | USD per million tokens, for models not in the table |
| `--max-concurrency` | `8` | Parallel LLM calls |
| `--samples` | `3` | Times each LLM question is asked; the majority answer is kept |
| `--temperature` | `0` | Sampling temperature, or `default` for the model's own setting |
| `--strict` | off | Stop at the first invalid answer instead of quarantining it |
| `--stub` | off | Offline keyword stub instead of Bedrock |

## Input contract

One JSON object per line in `--input`:

```json
{"document_id":"feed:123","text":"Apple beat revenue estimates...","source":"reuters","source_type":"news","published_at":"2026-11-09T20:40:00Z","observed_at":"2026-11-09T20:41:00Z","symbols":["AAPL"],"event_ids":["earnings:AAPL:2026Q4"],"url":"https://example.com/story"}
```

`document_id`, `text`, `source`, `source_type` (`news`, `filing`, `social`, `transcript`
or `fed`), `published_at`, `observed_at` and nonempty `symbols` are required. `event_ids`,
`url` and `engagement` (social posts only: upvotes or the platform's equivalent) are
optional, as are `collection` (`live`, the default, or `replay` for documents fetched later
for past windows), `text_kind` (`full`, the default, or `summary` when only a headline
and summary could be stored) and, for transcripts, `section` (`prepared` or `qa`; read
from the ID suffix when absent). Fed documents use the symbol `FED`.
Timestamps must include a timezone. Unknown fields fail validation. Use source-qualified
IDs. One ID with conflicting content stops the run.

Only supplied symbols that are also in `--symbols` are measured. The pipeline doesn't
discover tickers or fetch news. See [docs/inputs.md](docs/inputs.md) for what each kind
of input means, and [docs/data-sources.md](docs/data-sources.md) for where to get it.

`--events` lines look like
`{"event_id":"earnings:AAPL:2026Q4","symbol":"AAPL","event_type":"earnings","available_at":"2026-11-09T20:35:00Z","source":"sec-8k"}`.

## Outputs

Per cutoff, `--out-dir/<YYYYMMDDTHHMMSSZ>/` contains nine files:

- `measurements.jsonl`: one record per (document, symbol) with all specialist labels,
  quotes and deterministic fields
- `groupings.jsonl`: per stock, how documents were grouped into stories: the known
  same-story pairs, the grouping agent's answer in both orders, and the final grouping
- `stories.jsonl`: documents linked into stories
- `relations.jsonl`: how each document relates to its story's anchor
- `snapshots.jsonl`: one snapshot per symbol (fields in
  [design.md section 7](docs/design.md#7-snapshot-output-agents-4))
- `macro_measurements.jsonl`, `macro_snapshots.jsonl`: the Fed branch: one record per Fed
  document, and the `FED` macro snapshot (stance, focus, guidance, statement vs press
  conference; [design.md section 7](docs/design.md#7-snapshot-output-agents-4)). Empty when
  no Fed documents are in the window.
- `quarantine.jsonl`: steps that gave no valid answer after retries, with the error
- `trace.jsonl`: a local trace, one record per graph node run and per LLM call (stage,
  feature, stock, document, sample, order, duration, tokens, cost, cache hit, retries;
  never prompt or reply text). Summarise with `python scripts/trace_view.py <folder>`, or
  its gantt option (e.g. for AAPL) for a mermaid timeline of one stock's calls. Nothing is sent to a hosted
  tracing service, because prompts contain licensed text.

## Collect real documents (ingestion only)

`market-sentiment-collect <source>` fetches and archives documents in the input contract.
Collectors make **no LLM calls and never run the scoring pipeline**, so any source (news,
for example) can be ingested on its own and scored later. Where every source comes from,
where it is stored and how its timestamps are set: **[docs/data-provenance.md](docs/data-provenance.md)**.

| Command | Source | Default `--archive` |
| --- | --- | --- |
| `windows` | earnings windows (EDGAR) and FOMC dates (Fed calendar) → `windows.json` | `archive` |
| `edgar` | SEC 8-K + EX-99 (live, or `--windows` backfill as replay) | `archive` |
| `edgar-refetch` | re-download archived filings that hold the EDGAR viewer placeholder; appends corrected copies under the same IDs | `archive` |
| `fed` | FOMC statements, press-conference transcripts, minutes | `archive` |
| `news` | Finnhub company news, full article text | `s3://$ARCHIVE_BUCKET` |
| `transcripts` | earnings-call transcripts from `--list` or `--from-dir` | `s3://$ARCHIVE_BUCKET` |
| `forum` | Reddit posts via Arctic Shift (optional) | `s3://$ARCHIVE_BUCKET` |
| `news-reclean` | apply the current text cleaner to stored news, no refetch (new run, old runs retired) | `s3://$ARCHIVE_BUCKET` |
| `retire` | mark earlier S3 runs of a source as superseded (nothing is deleted) | `s3://$ARCHIVE_BUCKET` |

```bash
pip install -e '.[collect]'
SEC_USER_AGENT="market-sentiment research you@example.com" market-sentiment-collect windows --seasons 2 --meetings 4
market-sentiment-collect fed --meetings 4
FINNHUB_API_KEY=... market-sentiment-collect news --windows archive/windows.json --tickers AAPL MSFT --per-window 15
```

| Option | Commands | Default | Meaning |
| --- | --- | --- | --- |
| `--archive` | all | see above | A directory or `s3://bucket`. Licensed sources refuse paths inside the repository except `data/`. |
| `--universe` | windows, edgar | `config/universe.json` | Stocks, with their SEC CIKs |
| `--seasons` | windows | `2` | Earnings seasons per stock |
| `--meetings` | windows, fed | `4` | Most recent past FOMC meetings |
| `--archive-dir` | edgar | | Older name for `--archive`, still accepted |
| `--lookback-days` | edgar | `7` | Live mode: how far back to look for filings not yet collected |
| `--windows` | edgar, news, forum | | `windows.json` to collect for (replay) |
| `--tickers` | news, forum | all | Only these tickers |
| `--per-window` | news, forum | `15` / `10` | Items kept per ticker window |
| `--index-only` | news | off | Record the vendor's full item list (IDs and times, no text) per window, for attention counts; fetches no articles |
| `--live` | news | off | Mark as live (`observed_at` = fetch time) instead of replay |
| `--list` | transcripts | | Lines `TICKER URL [YYYY-MM-DD]`, e.g. `config/transcripts.txt` |
| `--from-dir` | transcripts | | Pasted files `TICKER_YYYY-MM-DD.txt` or `.html` |
| `--from-inbox` | transcripts | | The same file names, uploaded to the bucket's `inbox/transcripts/` folder (Actions: source `transcripts-inbox`) |
| `--source-label` | transcripts | `company-ir` (inbox), `motley-fool-transcript` (folder) | `source` recorded for imported files; it also prefixes their IDs |
| `--retire-source` | retire | | `news`, `transcripts` or `forum` |
| `--runs` | retire | | Run IDs to mark superseded (the timestamp in the S3 object names, e.g. `20261128T181240Z`) |
| `--reason` | retire | | Why, recorded in the marker |

Environment: `SEC_USER_AGENT` (EDGAR and windows), `FINNHUB_API_KEY` (news), and for S3
`ARCHIVE_BUCKET` (default `amzn-s3-ns-bucket7`), `ARCHIVE_AWS_ACCESS_KEY_ID`,
`ARCHIVE_AWS_SECRET_ACCESS_KEY`, `ARCHIVE_REGION` (default `us-east-1`).

GitHub Actions: `collect-edgar` collects live filings every 2 hours on weekdays and commits
to the `archive` branch. `collect` runs **one chosen collector per dispatch** (Actions →
collect → Run workflow). Public sources are committed to the `archive` branch; licensed ones
go to S3.

Bring everything here for scoring:

```bash
market-sentiment-archive pull --out data/archive
market-sentiment --input data/archive/*/*/documents*.jsonl --events data/archive/*/*/events*.jsonl ...
```

`pull` also takes `--bucket` (empty skips S3) and `--git-branch` (empty skips the `archive`
branch). Documents fetched now for past windows are `collection: "replay"` with
`observed_at = published_at`; see [ADR 0016](docs/decisions/0016-replay-data-and-storage-split.md).
Details of the EDGAR collector: [design.md section 9](docs/design.md#9-real-data-collection).

## Event-intelligence agents

On top of a scoring run, `market-sentiment-events` runs tool-using agents per story
([ADR 0022](docs/decisions/0022-event-intelligence-agent-layer.md)):
- an **analyst** searches and reads the archive (point in time) and writes an event record
  classified against `config/event_taxonomy.json`, every sentence and number citing a quote;
- a **verifier** checks each claimed number against SEC filings and call transcripts;
- a **critic** reviews the record against its evidence and sends it back for revision (at most twice);
- a **taxonomy steward** proposes new classes for unclassified events, which change nothing
  until a person approves them.

```bash
market-sentiment-events run --run-dir data/runs/poc-v2 --input data/archive/*/*/documents*.jsonl --symbols AAPL XOM
market-sentiment-events approve --run-dir data/runs/poc-v2 --proposal store_closures
```

| Option | Commands | Meaning |
| --- | --- | --- |
| `--run-dir` | run, approve | A scoring run's `--out-dir`; outputs go to its `events/` folder |
| `--input`, `--symbols`, `--window-hours` | run | Documents, stocks, and the retrieval window |
| `--taxonomy` | run, approve | Taxonomy file (default `config/event_taxonomy.json`) |
| `--store`, `--budget-usd`, `--stub` | run | Same answer cache and cap as scoring; `--stub` runs offline |
| `--proposal` | approve | The taxonomy proposal ID a person approves |

## Load into EDMP

`market-sentiment-load-edmp` loads a run's snapshots into an EDMP PostgreSQL warehouse
([ADR 0017](docs/decisions/0017-edmp-connection.md)). Fed macro snapshots join every EDMP
asset by date. Stock snapshots load only for symbols EDMP already has; the loader never
creates assets. Stock snapshots are also rolled up to EDMP's ETFs (`config/etf_map.json`:
XLK, XLE, XLF, XLV, QQQ, SPY) and load against those, which EDMP has. What goes in and its
limits: [docs/edmp-inputs.md](docs/edmp-inputs.md).

```bash
pip install -e '.[postgres]'
EDMP_DATABASE_URL=postgresql://user:pass@host/edmp market-sentiment-load-edmp --run-dir data/runs/poc --apply-schema --no-stocks --pin
```

| Option | Meaning |
| --- | --- |
| `--run-dir` | A scoring run's `--out-dir` (one subfolder per cutoff) |
| `--dsn` | Connection string; default `EDMP_DATABASE_URL` |
| `--apply-schema` | Create the sentiment tables and the opt-in view (`sql/`) first |
| `--macro-only` | Load only the Fed snapshots |
| `--no-stocks` | Load the Fed snapshots and the ETF rollup only (EDMP has none of the stocks yet) |
| `--pin` | Pin the loaded model, rules and prompt version for the training view |

Then query `analytics.v_training_dataset_with_etf_sentiment`: EDMP's training rows plus the
latest Fed, stock, event and ETF features available at 16:00 New York time on each trading
date (`v_training_dataset_with_sentiment` and `_with_events` are the narrower views).

## Evaluate against hand labels

`scripts/label_check.py` relabels a stratified sample with a stronger model (Claude Opus
4.5, same prompts), writes a sheet of the disagreements with the text both models read,
and turns the owner's verdicts into accuracy per field ([docs/label-check.md](docs/label-check.md)).
[eval/README.md](eval/README.md) has the labelling guide.
`scripts/sample_eval_set.py` draws a stratified sample to label, and
`scripts/agreement_report.py` compares a run with the labels: per-field accuracy,
self-agreement, story grouping and order checks.

## Time and point-in-time rules

A document is available at `max(published_at, observed_at)` and counts only inside
`(as_of - window_hours, as_of]`. Old stories discovered today become available today.
Preserve real first-seen times when ingesting; don't invent historical observation times.
Text fetched later for a past window has none, so it is marked `collection: "replay"` with
`observed_at = published_at`, and snapshots report `replay_share`.
Change over time reads only snapshots strictly before the cutoff, computed with the same
model, rules, prompts and window.

This enforces input availability, not historical tradability. Historical rescoring is a
research replay: an LLM's training data may include later events, and scoring latency is
not simulated. Use archived inputs and a pinned model and prompt version for backtests.

## Reuse AFDR

[AFDR](https://github.com/will13cb/AFDR) already supplies ingestion and provenance. Its
`raw.documents` maps onto this input contract:

| AFDR column | Input field |
| --- | --- |
| `document_id` | `document_id` (prefix with `afdr:`) |
| `raw_text` | `text` |
| `source` | `source` (and set `source_type`) |
| `published_ts` | `published_at` |
| `retrieved_at` | `observed_at` |
| `url` | `url` |
| `ticker` | `symbols` for an explicitly linked company |

## Validate

```bash
pip install -e '.[dev]'
ruff check .
python scripts/check_docs.py
pytest -q
```

Tests run offline with the stub and a fake Bedrock client; no test calls a paid API.
GitHub Actions runs them on Python 3.11 and 3.12, plus an offline smoke run.

`scripts/check_docs.py` fails when the docs no longer match the code: undocumented CLI
flags, documented flags the CLI doesn't define, input fields, snapshot fields, rule names
and graph nodes. In Claude Code, `.claude/settings.json` runs it as a hook after every
edit to a `.py` or `.sql` file outside `tests/`.
