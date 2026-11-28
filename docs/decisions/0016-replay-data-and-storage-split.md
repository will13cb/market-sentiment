# 0016. Replay data for past windows; public archive branch vs private S3

- **Status:** accepted (choices by the project owner)
- **Date:** 2026-11-28

## Context

The goal of this stage is a proof of concept that shows the agent system on real text from
several source types, not a backtest. That needs documents from past earnings seasons and
FOMC meetings now, which live collection can't give. Some of that text (news articles,
call transcripts, Reddit posts) is copyrighted by others; the repository is public. The
owner wants full article text stored, and wants ingestion runnable without scoring.

## Decision

- **Replay rule.** Text fetched now for a past window gets `collection: "replay"` and
  `observed_at = published_at`. It isn't given an invented first-seen time silently: the
  field says what it is, and snapshots report `replay_share`. Live EDGAR collection stays
  `collection: "live"`.
- **Text length.** Full text is stored. Agents read the first `AGENT_TEXT_CHARS` (6,000)
  characters and quotes are checked against that excerpt; collectors split long texts into
  numbered sections sharing one event ID. Articles that can't be extracted are stored as
  headline + summary with `text_kind: "summary"`.
- **Storage split.** Public-domain text (SEC, Federal Reserve) goes to the public `archive`
  branch. Licensed text (news, transcripts, forum) goes only to the private S3 bucket
  `amzn-s3-ns-bucket7`, as one immutable object per collector run (`If-None-Match: *`),
  with "already collected" IDs from listing `<source>/index/`. The collector refuses
  licensed text for paths inside the repository except the git-ignored `data/`.
- **Keys.** A write-scoped key for GitHub Actions (repository secrets) and a read-only key
  for the scoring session (environment variables), separate from the Bedrock `AWS_*`
  variables.
- **Corrections are append-only too.** A run found to be wrong is retired with a marker
  object (`<source>/retired/<run>.txt`, with the reason); pull and "already collected" skip
  it, and the source is collected again. Nothing is deleted, so the history of what was
  collected, and why it was replaced, stays auditable.
- **Ingestion is separate.** Each source is its own `market-sentiment-collect` subcommand
  and its own `collect` workflow dispatch; none of them call an LLM or run the pipeline.
  `market-sentiment-archive pull` brings both stores into `data/archive/` for scoring.

## Consequences

- Replay snapshots demonstrate the system and are not evidence for a backtest; the share
  is visible in every snapshot.
- The corpus is reproducible from `windows.json` plus append-only stores, and nothing
  licensed is ever published by the project.
- Text extraction from arbitrary news sites is best-effort; `text_kind` records where it
  failed rather than hiding it.
- A reader without the S3 key can still run everything on the public sources.
