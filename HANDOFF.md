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

## Done

- Agent graph with **six subgraphs**: news, filing, social, transcript_prepared,
  transcript_qa, and fed (a macro branch producing a separate `FED` macro snapshot).
  Prompts agents-v4, rules rules-5, snapshot agents-4, macro-1 (ADR 0018).
- Collectors (ingestion only): windows, edgar, fed, news (+ text cleaner `clean-1`,
  `news-reclean`), transcripts (Fool list, local folder, or S3 `inbox/transcripts/`),
  forum, retire. `market-sentiment-archive pull` brings S3 and the archive branch here.
- Corpus: 10 stocks x 2 earnings windows (TSLA/XOM fixed), 4 FOMC meetings; about 70
  filing docs, 58 Fed sections, 344 news, 22 transcripts (2 from company IR files).
- 84 offline tests (+5 PostgreSQL tests with EDMP_TEST_DATABASE_URL), docs check clean.
- EDMP connection: sql/, market-sentiment-load-edmp (ADR 0017); Fed snapshots load, stocks wait for EDMP assets.
- Full real-corpus run: 49 cutoffs, $4.87 (outputs in git-ignored data/runs/poc).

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
