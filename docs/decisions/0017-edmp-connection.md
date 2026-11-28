# 0017. Connect to EDMP: snapshot tables, an opt-in view, a loader that never creates assets

- **Status:** accepted (choices by the project owner); supersedes 0006 for the proof of
  concept. Production use still waits for validated features.
- **Date:** 2026-11-28

## Context

The proof of concept should show the path from agent snapshots into EDMP's warehouse. The
real EDMP schema (`will13cb/edmp_engine`, commit d7e2fe2) is PostgreSQL with `raw`,
`staging` and `analytics` layers. Its universe is 15 ETFs (SPY, QQQ, TLT, sector SPDRs and
others), keyed by `staging.assets.asset_id`, and its training rows are
`analytics.v_training_dataset` (features at a trading date, labels for the next day). None
of this project's 10 stocks are EDMP assets.

## Decision

- **Tables** (`sql/001_agent_snapshots.sql`), each with the full snapshot as `jsonb` plus
  scalar columns, keyed by time and model, rules and prompt version:
  - `analytics.macro_sentiment_snapshots`: the Fed macro snapshot. It is keyed by time
    only, so it joins to every EDMP asset, which fits EDMP as it is.
  - `analytics.agent_sentiment_snapshots`: stock snapshots, with a foreign key to
    `staging.assets`.
- **Opt-in view** (`sql/002_agent_training_view.sql`):
  `analytics.v_training_dataset_with_sentiment` adds the latest snapshot available at
  **16:00 New York time** on each trading date, and no older than its window. EDMP's own
  view is untouched.
- **Pinned version:** the view only joins the version pinned in the one-row table
  `analytics.sentiment_feature_set`, so model, prompt and rules versions never mix in a
  training set.
- **Loader** `market-sentiment-load-edmp`: one transaction, with upserts on the full key.
  - Fed snapshots always load.
  - Stock snapshots load only for symbols already in `staging.assets`. An unknown symbol
    stops the load and nothing is written; `--macro-only` skips stocks.
  - It never creates assets. Adding stocks is a change in EDMP (`config/assets.csv`), made
    there.
- **Tests:** against a real PostgreSQL. CI runs a service; the tests use a minimal
  excerpt of EDMP's schema.

## Consequences

- With EDMP as it is today, only the Fed features reach its training rows. The stock path
  is ready and tested, and needs the stocks added on the EDMP side.
- Every replay snapshot has `replay_share` > 0. Joined to EDMP rows, it demonstrates the
  join; it is not evidence of predictive value.
- The tests' schema excerpt must follow EDMP when `staging.assets` or
  `v_training_dataset` change.
