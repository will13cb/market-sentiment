# Market sentiment agents

A **multi-agent LangGraph pipeline** that measures stock market sentiment from
timestamped news, company filings and Reddit-style posts. It produces, per stock and
cutoff time, a snapshot of many features: what happened, how factual it is, crowd
emotion, fact vs perception, change over time, and how much of the picture the analysed
stories cover.

Current scope: **individual US stocks**. The data and features are destined for
[EDMP Engine](https://github.com/will13cb/edmp_engine) (integration deferred, see
[ADR 0006](docs/decisions/0006-defer-edmp-integration.md)).

- **Design:** [docs/design.md](docs/design.md), the living design document, with
  [decision records](docs/decisions/README.md)
- **Graph diagrams:** [docs/orchestration.md](docs/orchestration.md)
- **All docs:** [docs/README.md](docs/README.md)

```mermaid
flowchart LR
    A[Documents + known events] --> B[prepare]
    B --> C[news / filing / social subgraphs<br/>feature specialists in parallel]
    C --> D[grouping agent: stories,<br/>then relations]
    D --> E[snapshots: features, fact vs perception,<br/>change over time, coverage]
    E --> F[reading agent]
    F --> G[JSONL outputs]
    H[(SQLite: cache, spend, history)] -.-> C & E
```

## Run offline (no API key)

Python 3.11+:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
market-sentiment --stub --input examples/documents.jsonl --events examples/events.jsonl \
  --symbols AAPL MSFT NVDA --as-of 2026-11-09T23:00:00Z 2026-11-10T23:00:00Z
```

`--stub` replaces the LLM with a keyword heuristic, so the whole graph runs offline for
tests and demos. It is not a measurement model. The examples are **synthetic**: see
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
across all runs against one store is capped by `--budget-usd` (default $10). Any other
Bedrock model works with `--model`; give `--price-in` and `--price-out` if it isn't in the
built-in price table. Claude Haiku 4.5
(`us.anthropic.claude-haiku-4-5-20251001-v1:0`) is the quality reference.

## CLI options

| Option | Default | Meaning |
| --- | --- | --- |
| `--input` | required | One or more document JSONL files, e.g. `archive/documents/*.jsonl` |
| `--events` | none | One or more known-event JSONL files, for known-event coverage |
| `--symbols` | required | Stocks to snapshot, e.g. `AAPL MSFT NVDA` |
| `--as-of` | one of these two | One or more cutoffs, ISO-8601 with timezone. Run oldest first. |
| `--as-of-file` | | A file with one cutoff per line (for backfills) |
| `--window-hours` | `24` | Lookback window `(as_of - window, as_of]` |
| `--out-dir` | `data/runs` | One subfolder per cutoff with the six output files |
| `--store` | `data/store.sqlite` | SQLite cache, spend ledger and snapshot history |
| `--model` | `openai.gpt-oss-120b-1:0` | Bedrock model ID |
| `--region` | `us-east-1` | Bedrock region |
| `--budget-usd` | `10` | Total spend cap across all runs on this store |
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

`document_id`, `text`, `source`, `source_type` (`news`, `filing` or `social`),
`published_at`, `observed_at` and nonempty `symbols` are required. `event_ids`, `url` and
`engagement` (social posts only: upvotes or the platform's equivalent) are optional.
Timestamps must include a timezone. Unknown fields fail validation. Use source-qualified
IDs. One ID with conflicting content stops the run.

Only supplied symbols that are also in `--symbols` are measured. The pipeline doesn't
discover tickers or fetch news. See [docs/inputs.md](docs/inputs.md) for what each kind
of input means, and [docs/data-sources.md](docs/data-sources.md) for where to get it.

`--events` lines look like
`{"event_id":"earnings:AAPL:2026Q4","symbol":"AAPL","event_type":"earnings","available_at":"2026-11-09T20:35:00Z","source":"sec-8k"}`.

## Outputs

Per cutoff, `--out-dir/<YYYYMMDDTHHMMSSZ>/` contains six files:

- `measurements.jsonl`: one record per (document, symbol) with all specialist labels,
  quotes and deterministic fields
- `groupings.jsonl`: per stock, how documents were grouped into stories: the known
  same-story pairs, the grouping agent's answer in both orders, and the final grouping
- `stories.jsonl`: documents linked into stories
- `relations.jsonl`: how each document relates to its story's anchor
- `snapshots.jsonl`: one snapshot per symbol (fields in
  [design.md section 7](docs/design.md#7-snapshot-output-agents-3))
- `quarantine.jsonl`: steps that gave no valid answer after retries, with the error

## Collect real filings (SEC EDGAR)

`market-sentiment-collect edgar` fetches new 8-K filings for the stocks in
`config/universe.json` (10 large caps; edit to change) and appends them to an archive in
the input contract, with known events for coverage. It makes no LLM calls and costs
nothing. SEC requires a User-Agent naming you and a contact email:

```bash
SEC_USER_AGENT="market-sentiment research you@example.com" \
  market-sentiment-collect edgar --universe config/universe.json --archive-dir archive --lookback-days 7
```

| Option | Default | Meaning |
| --- | --- | --- |
| `--universe` | `config/universe.json` | Stocks to collect, with their SEC CIKs |
| `--archive-dir` | `archive` | Archive root; files are only ever appended to |
| `--lookback-days` | `7` | How far back to look for filings not yet collected |

`published_at` is EDGAR's "Accepted" time; `observed_at` is when the collector fetched the
filing. The GitHub Actions workflow `collect-edgar` runs it every 2 hours on weekdays and
commits to the `archive` branch. Set the repository variable `SEC_USER_AGENT` (Settings →
Secrets and variables → Actions → Variables) for it to run. Score archived days with
`--input archive/documents/*.jsonl --events archive/events/*.jsonl`. Details:
[design.md section 9](docs/design.md#9-real-data-collection-edgar).

## Evaluate against hand labels

[eval/README.md](eval/README.md) has the labelling guide.
`scripts/sample_eval_set.py` draws a stratified sample to label, and
`scripts/agreement_report.py` compares a run with the labels: per-field accuracy,
self-agreement, story grouping and order checks.

## Time and point-in-time rules

A document is available at `max(published_at, observed_at)` and counts only inside
`(as_of - window_hours, as_of]`. Old stories discovered today become available today.
Preserve real first-seen times when ingesting; don't invent historical observation times.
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
