# Market sentiment → EDMP features

Current scope: **individual US stocks**. See [docs/](docs/README.md) for the kinds of
sentiment input ([docs/inputs.md](docs/inputs.md)) and where to get them
([docs/data-sources.md](docs/data-sources.md)).

A small Python **LangGraph** pipeline that scores timestamped text and exports
per-asset sentiment features. It plugs into
[EDMP Engine](https://github.com/will13cb/edmp_engine)'s PostgreSQL warehouse.
Asset/event relationships are supplied by the caller, ready for a separate linking engine.

```mermaid
flowchart LR
    A[Document JSONL + explicit symbols] --> B[Validate, deduplicate, filter by cutoff]
    B --> C[Score sentiment]
    C --> D[Aggregate per symbol]
    D --> E[Feature CSV]
    C --> F[Evidence JSONL with document and event IDs]
    E --> G[Optional EDMP PostgreSQL loader]
```

Node-by-node diagrams of the LangGraph state are in
[docs/orchestration.md](docs/orchestration.md).

## Run locally

Python 3.11+:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
market-sentiment \
  --input examples/documents.jsonl \
  --symbols AAPL MSFT NVDA \
  --as-of 2026-11-09T21:00:00Z
```

This synthetic example writes `data/features.csv` and `data/evidence.jsonl`.
AAPL has two scored documents, MSFT one, and NVDA no coverage. A third document,
published after the cutoff, is excluded. No API key or live data feed is needed.
The pipeline reads your supplied texts; it does not scrape news.

For locked dependencies with [uv](https://docs.astral.sh/uv/), use
`uv sync --locked --extra dev --extra postgres` and prefix commands with `uv run`.
The included `uv.lock` also covers optional OpenAI and Bedrock dependencies.

Default scoring uses **VADER**, a reproducible generic text-tone baseline. It is
not a finance-trained model and gives the same text score to each supplied symbol.
For asset-specific financial sentiment, install the optional OpenAI integration:

```bash
pip install -e '.[openai]'
# Set OPENAI_API_KEY in your environment; never commit it.
market-sentiment --input examples/documents.jsonl --symbols AAPL MSFT \
  --as-of 2026-11-09T21:00:00Z --scorer openai --model gpt-4.1-mini
```

The model returns a validated score in [-1, 1]. Provider/schema errors abort
the batch; they do not become neutral observations. Calls are sequential, one
per eligible document/symbol pair. This minimal version has no response cache;
reruns can incur charges and LLM outputs can vary. Pin a model snapshot for
experiments. The OpenAI path requires credentials and is not live-API tested here.

## AWS Bedrock

Kimi is the default Bedrock model; Claude and GPT-OSS are selectable. Install
`pip install -e '.[bedrock]'` and configure AWS credentials through your environment's
identity, profile, or role. Never commit keys. Set these non-secret configuration values:

```bash
export AWS_REGION=your-aws-region
export BEDROCK_KIMI_MODEL_ID=your-exact-kimi-model-id-or-inference-profile-arn
export BEDROCK_CLAUDE_MODEL_ID=your-exact-claude-model-id-or-inference-profile-arn
export BEDROCK_GPT_OSS_MODEL_ID=your-exact-gpt-oss-model-id-or-inference-profile-arn

# Kimi is selected by default with --scorer bedrock.
market-sentiment --scorer bedrock --input examples/documents.jsonl \
  --symbols AAPL MSFT --as-of 2026-11-09T21:00:00Z

# Select --bedrock-model claude or --bedrock-model gpt-oss for alternatives.
```

Only the selected model's variable is required. `--model` overrides its exact
ID/ARN and `--region` overrides SDK region configuration (`AWS_REGION`, then
`AWS_DEFAULT_REGION`). No marketing name is assumed to be a valid model ID. Confirm the chosen model/profile supports the
Bedrock **Converse** API in your region, with `bedrock:InvokeModel` permission.

All models use the same financial sentiment prompt and validated score contract.
Incomplete, filtered, malformed, or failed responses abort scoring; there is no
automatic fallback. The scorer metadata records the exact ID/profile ARN and
prompt version. Use different output/evidence paths for model comparisons and
pin the corresponding scorer in the EDMP training view.

The general CLI default remains VADER for the no-key demo. Bedrock defaults to
Kimi. Tests stub Bedrock responses; live compatibility and permissions still
need AWS credentials, a region, and exact model identifiers.

## CLI options

| Option | Default | Meaning |
| --- | --- | --- |
| `--input` | required | UTF-8 document JSONL (see the input contract below) |
| `--symbols` | required | Stock symbols to export, e.g. `AAPL MSFT NVDA` |
| `--as-of` | required | Snapshot cutoff, ISO-8601 with timezone |
| `--window-hours` | `24` | Lookback window `(as_of - window, as_of]` |
| `--output` | `data/features.csv` | Feature CSV path |
| `--evidence` | `data/evidence.jsonl` | Per-document evidence path; must differ from `--output` and `--input` |
| `--scorer` | `vader` | `vader`, `openai` or `bedrock` |
| `--model` | per scorer | OpenAI model, or exact Bedrock model ID/profile ARN |
| `--bedrock-model` | `kimi` | Bedrock family: `kimi`, `claude` or `gpt-oss` |
| `--region` | SDK config | AWS region for Bedrock |

## Input contract

One JSON object per line:

```json
{"document_id":"feed:123","text":"Strong earnings lifted confidence.","source":"my-feed","published_at":"2026-11-09T15:00:00Z","observed_at":"2026-11-09T15:01:00Z","symbols":["AAPL"],"event_ids":["my-event:42"],"url":"https://example.com/story"}
```

`document_id`, `text`, `source`, both timestamps, and nonempty `symbols` are
required. `event_ids` and `url` are optional. Timestamps must include an offset.
Use source-qualified document and event IDs; EDMP numeric event IDs are not
assumed to be stable across database rebuilds. Unknown fields fail validation.

Only caller-supplied symbols intersecting `--symbols` are scored. No ticker
discovery, macro exposure inference, or event linking takes place. Identical
document IDs deduplicate within a batch; conflicting content under one ID fails.
Syndicated stories with different IDs still count separately.

## Time and features

Each snapshot uses `available_at = max(published_at, observed_at)` and the window
`(as_of - window_hours, as_of]` (default 24 hours). Thus old stories discovered
today become available today. Preserve real first-seen timestamps when ingesting;
do not fabricate historical observation times. All comparisons use aware times.
`trading_date` is the New York calendar date of `as_of`; the caller must schedule
snapshots on actual trading sessions at the intended decision time.

For each requested symbol the CSV contains:

| Feature | Meaning |
| --- | --- |
| `sentiment_mean` | Equal-weight mean of document scores |
| `sentiment_std` | Population standard deviation; zero for one observation |
| `sentiment_positive_share` | Share of scores > 0.05 |
| `sentiment_negative_share` | Share of scores < -0.05 |
| `sentiment_document_count` | Deduplicated document coverage |

Metadata includes `schema_version`, `symbol`, `trading_date`, `as_of`,
`window_hours`, and `scorer`. No coverage produces count 0 and null statistics,
not a fabricated neutral score. Evidence retains the complete input document,
symbol, score and scorer, including any supplied event references.

This enforces input availability, not a proof of historical tradability. Historical
rescoring is a research replay: modern LLM training data may include later events,
and scoring latency is not simulated. A live system must finish scoring before
its decision deadline. Use archived inputs and a pinned scorer for backtests.

## Connect to EDMP

The adapter matches EDMP's `staging.assets(asset_id, symbol)` and
`analytics.v_training_dataset`. It adds a separate `analytics.sentiment_features`
table and the opt-in `analytics.v_training_dataset_sentiment` view; EDMP's existing
price baseline is unchanged. Apply these files to your EDMP database:

```bash
pip install -e '.[postgres]'
psql -v ON_ERROR_STOP=1 -d edmp_engine -f sql/001_sentiment.sql
psql -v ON_ERROR_STOP=1 -d edmp_engine -f sql/002_training_view.sql
python -m market_sentiment.edmp data/features.csv
```

The loader uses `DATABASE_URL` if set, otherwise `dbname=edmp_engine` through
libpq. It resolves symbols to existing asset IDs, rejects unknown assets before
writing, and upserts snapshots transactionally. It never creates assets.

The example view selects the latest same-date snapshot at or before **16:00
America/New_York**, pinned to VADER and a 24-hour lookback. Update its scorer
filter for an OpenAI experiment. Substitute actual calendar decision cutoffs
before using early-close sessions or other markets. It neither carries forward
stale snapshots nor duplicates training rows when multiple snapshots exist.

To train with these features in your EDMP fork:

1. Read `analytics.v_training_dataset_sentiment` instead of the baseline view.
2. Add the five feature names above to `FEATURE_COLUMNS`; bump `FEATURE_SET_VERSION`.
3. Fit missing-value imputation on training rows inside each fold. Preserve the
   count feature so missing coverage stays distinguishable from neutral tone.
4. Compare against the existing price-only model on the same dates and folds,
   retaining EDMP's embargo, costs and calibration checks.

No predictive edge is assumed. Your future linking engine can use evidence IDs
to produce better explicit asset assignments, then rerun this pipeline.

## Reuse AFDR

[AFDR](https://github.com/will13cb/AFDR) already supplies useful ingestion and
provenance. Its `raw.documents` maps directly to this input contract:

| AFDR column | Sentiment input |
| --- | --- |
| `document_id` | `document_id` (prefix with `afdr:`) |
| `raw_text` | `text` |
| `source` | `source` |
| `published_ts` | `published_at` |
| `retrieved_at` | `observed_at` |
| `url` | `url` |
| `ticker` | `symbols` for an explicitly linked corporate asset |

AFDR's ETF/macro exposure mapping still needs your explicit research assumptions
or future linking engine. A FOMC document has no automatic SPY/TLT assignment.
Its hawkish/dovish deltas are a separate candidate feature, not interchangeable
with positive/negative tone. Its event export contains structured events; use
the original document text here rather than treating numeric surprises as prose.

## Validate

```bash
pip install -e '.[dev,postgres]'
ruff check .
python scripts/check_docs.py
pytest -q
# To include database tests, point at an EMPTY disposable database:
TEST_DATABASE_URL=postgresql:///sentiment_test pytest -q
```

Database tests roll back their fixtures. GitHub Actions runs the suite with a
PostgreSQL 16 service on Python 3.11 and 3.12. No test calls a paid model API.

`scripts/check_docs.py` fails when the docs no longer match the code: undocumented
CLI flags or choices, documented flags the CLI does not define, missing input or output
fields, undocumented environment variables, and missing or stale SQL references. It
cannot judge prose. In Claude Code, `.claude/settings.json` runs it as a hook after
every edit to a `.py` or `.sql` file, outside `tests/`.
