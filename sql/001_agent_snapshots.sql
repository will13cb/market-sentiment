-- market-sentiment -> EDMP: snapshot tables (ADR 0017).
-- Apply after EDMP's own sql/00_schema.sql (needs staging.assets). Idempotent.
-- Nothing here creates assets: stock snapshots load only for symbols EDMP already has.

BEGIN;

CREATE SCHEMA IF NOT EXISTS analytics;

-- The Federal Reserve macro snapshot (schema macro-1). Keyed by time, not by asset, so it
-- joins to every EDMP asset by date.
CREATE TABLE IF NOT EXISTS analytics.macro_sentiment_snapshots (
  symbol                  text NOT NULL,            -- 'FED'
  as_of                   timestamptz NOT NULL,
  window_hours            integer NOT NULL,
  model                   text NOT NULL,
  rules_version           text NOT NULL,
  prompt_version          text NOT NULL,
  schema_version          text NOT NULL,
  document_count          integer NOT NULL,
  stance_balance          double precision,         -- hawkish +, dovish -, in [-1, 1]
  statement_presser_gap   double precision,         -- press conference minus statement
  guidance_certainty_mean double precision,
  stance_change           double precision,
  replay_share            double precision,
  label_agreement_mean    double precision,
  snapshot                jsonb NOT NULL,           -- the full snapshot, as written
  loaded_at               timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT macro_sentiment_snapshots_pk
    PRIMARY KEY (symbol, as_of, window_hours, model, rules_version, prompt_version),
  CONSTRAINT macro_sentiment_balance_bounds
    CHECK (stance_balance IS NULL OR (stance_balance >= -1 AND stance_balance <= 1)),
  CONSTRAINT macro_sentiment_replay_bounds
    CHECK (replay_share IS NULL OR (replay_share >= 0 AND replay_share <= 1))
);

-- Per-stock agent snapshots (schema agents-4), for assets that exist in staging.assets.
CREATE TABLE IF NOT EXISTS analytics.agent_sentiment_snapshots (
  asset_id                bigint NOT NULL,
  as_of                   timestamptz NOT NULL,
  window_hours            integer NOT NULL,
  model                   text NOT NULL,
  rules_version           text NOT NULL,
  prompt_version          text NOT NULL,
  schema_version          text NOT NULL,
  document_count          integer NOT NULL,
  tone_mean               double precision,
  fact_perception_gap     double precision,
  management_tone_mean    double precision,
  qa_pressure_mean        double precision,
  retail_news_gap         double precision,
  off_target_news_share   double precision,
  replay_share            double precision,
  label_agreement_mean    double precision,
  sufficient              boolean NOT NULL,
  snapshot                jsonb NOT NULL,
  loaded_at               timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT agent_sentiment_snapshots_pk
    PRIMARY KEY (asset_id, as_of, window_hours, model, rules_version, prompt_version),
  CONSTRAINT agent_sentiment_snapshots_asset_fk
    FOREIGN KEY (asset_id) REFERENCES staging.assets(asset_id),
  CONSTRAINT agent_sentiment_replay_bounds
    CHECK (replay_share IS NULL OR (replay_share >= 0 AND replay_share <= 1))
);

-- Which snapshot version the training view uses. Exactly one row: features from different
-- models, prompts or rules are never mixed in one training set.
CREATE TABLE IF NOT EXISTS analytics.sentiment_feature_set (
  one_row         boolean PRIMARY KEY DEFAULT true CHECK (one_row),
  model           text NOT NULL,
  rules_version   text NOT NULL,
  prompt_version  text NOT NULL,
  window_hours    integer NOT NULL
);

COMMIT;
