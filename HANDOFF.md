# Handoff note (2026-11-28)

Read `AGENTS.md` first (commands and project rules), then `docs/design.md` and
`docs/data-provenance.md`. The approved plan is reproduced at the end of this note.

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

1. **Phase D: new subgraphs.** Today `fed` and `transcript` documents are stored but
   skipped by the router (`dispatch_sources` in `graph.py`, which checks
   `SOURCE_FEATURES` in `schemas.py`).
   - **Fed:** specialists `policy_stance` (hawkish, dovish, neutral, mixed; magnitude;
     quote), `policy_focus` (inflation, labor, growth, financial_conditions,
     balance_sheet, other) and `guidance` (easing, holding, tightening, unclear;
     certainty). Output a `MacroSnapshot` for symbol `FED` to `macro_snapshots.jsonl`.
   - **Transcript:** `event`, `fact`, `relevance`, plus `management` (tone confident,
     cautious or defensive; guidance raised, maintained, lowered or none) for prepared
     sections, and `qa_pressure` (analyst skepticism low, medium or high; contested
     topic) for Q&A sections.
   - **New snapshot fields:** `management_tone_counts`, `qa_pressure_mean`,
     `retail_news_gap` (forum tone minus news tone). Prepared remarks count as factual.
     `EXPECTED_SOURCES["earnings"]` gains `transcript`.
   - **Relevance labels:** add `peer` and `roundup`. Finnhub tags every mentioned ticker,
     so market wraps and competitor stories come in. Report their share as a finding.
   - Bump to agents-v4, rules-5 and snapshot schema agents-4; ADR 0018; stub-model tests.
2. **One-window live run** (AAPL's latest earnings plus the Oct 28 FOMC, about $0.50),
   check the outputs, then the full corpus under $25.
3. **Phase E: EDMP.** Read the real schema in `will13cb/edmp_engine` first. Write
   `sql/001_agent_snapshots.sql` (`analytics.agent_sentiment_snapshots` and
   `macro_sentiment_snapshots`, keyed by asset, as_of, model, rules and prompt version,
   with jsonb for the full snapshot) and an opt-in training view at a 16:00 ET cutoff.
   Build the loader `market-sentiment-load-edmp` (psycopg, a `postgres` extra; upserts
   that fail on unknown symbols), with a Postgres service in CI. ADR 0017.
4. **`docs/poc-report.md`:** corpus counts, agreement, order checks, quarantines, example
   divergences, Fed stance across 4 meetings, cost.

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
