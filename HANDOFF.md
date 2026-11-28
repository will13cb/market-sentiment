# Handoff note (2026-11-28)

Read `AGENTS.md` first (commands and project rules), then `docs/design.md` and
`docs/data-provenance.md`.

## What we're building

A proof of concept of a multi-agent LangGraph system for single-stock sentiment, on a
small real corpus: 10 large caps (`config/universe.json`), their last 2 earnings seasons,
and the last 4 FOMC meetings. Per stock and cutoff it produces a snapshot: event types,
fact vs perception gap, crowd mood, story coverage, agreement across repeated samples,
order checks, quarantine counts. Model: GPT-OSS-120B on AWS Bedrock
(`openai.gpt-oss-120b-1:0`), 3 samples at temperature 0, budget cap `--budget-usd 25`
(about $0.23 spent so far, in `data/store.sqlite`). Later: load snapshots into the owner's
EDMP Postgres project (`will13cb/edmp_engine`).

## Done (all on `main`, CI green)

- Agent graph: source subgraphs (news, filing, social) with event, fact, crowd, relevance
  and integrity specialists; grouping agent; relation agent; reading agent; deterministic
  analytics; SQLite cache, spend ledger and history (`src/market_sentiment/`).
- Collectors, ingestion only and separate from scoring
  (`src/market_sentiment/collect/`): `windows`, `edgar`, `fed`, `news` (Finnhub plus full
  article text), `transcripts` (Motley Fool), `forum` (Arctic Shift), `retire`. GitHub
  workflow `collect` runs one per dispatch; `collect-edgar` runs on a schedule.
- `market-sentiment-archive pull --out data/archive` brings S3 and the `archive` branch
  here.
- Collected so far: 58 filings, 58 Fed sections, 299 news articles (168 full text), 20
  transcripts.
- Last commit fixed: transcript extraction (parser `fool-2`), TSLA/XOM earnings windows,
  and added run retirement.

## Waiting on the owner (Actions → collect, in order)

1. `windows`. **The new XOM CIK 2115436 is unverified**; if SEC returns 404, set
   `earnings_dates` for XOM in `config/universe.json` instead (supported).
2. `retire`: source `transcripts`, runs `20261128T181240Z`, reason
   `parser fool-1 kept site navigation and summary`.
3. `transcripts`.
4. `news` with tickers `TSLA XOM`.
5. `edgar-backfill`.

Then pull again and check: transcripts should have `prepared-*` and `qa-*` sections.

## Next work, in order

Follow [docs/roadmap.md, "Proof-of-concept stage"](docs/roadmap.md#proof-of-concept-stage-now):
P2 (the Fed and transcript subgraphs, with `peer`/`roundup` relevance labels, specified
there), P3 (a one-window live run, then the full corpus), P4 (EDMP: read the real schema
in `will13cb/edmp_engine` first), P5 (`docs/poc-report.md`). The roadmap is the source of
truth; this note only says where things stand.

## Files involved

- Last edits: `collect/transcripts.py`, `collect/windows.py`, `collect/edgar.py`,
  `collect/storage.py`, `collect/cli.py`, `.github/workflows/collect.yml`,
  `tests/test_collectors.py`.
- Next: `schemas.py`, `prompts.py`, `graph.py`, `analytics.py`, `rules.py`.

## Errors

None open: 67 tests pass, ruff is clean, and the docs check is up to date. The one pytest
warning is harmless. The GitHub Actions "Node.js 20 is deprecated" annotation is harmless.

## Environment notes

- Bedrock auth is `AWS_BEARER_TOKEN_BEDROCK`, region us-east-1.
- S3 reads use a read-only key in `ARCHIVE_AWS_ACCESS_KEY_ID` /
  `ARCHIVE_AWS_SECRET_ACCESS_KEY` / `ARCHIVE_BUCKET`, kept separate from the Bedrock
  `AWS_*` variables.
- In GitHub: secrets `AWS_ARCHIVE_*` (writer key) and `FINNHUB_API_KEY`; variables
  `ARCHIVE_BUCKET` and `SEC_USER_AGENT`.
- The `SEC_USER_AGENT` variable contains the owner's email and is printed in Actions logs.
  Suggest moving it to a secret if the repo is public.
- Score pulled data:
  `market-sentiment --input data/archive/*/*/documents*.jsonl --events data/archive/*/*/events*.jsonl --symbols AAPL ... --as-of ...`
  (see the README for flags).
