-- market-sentiment -> EDMP: stock sentiment rolled up to EDMP's ETFs (config/etf_map.json).
-- Apply after 001-003. The ETFs already exist in staging.assets; nothing creates assets.

BEGIN;

CREATE TABLE IF NOT EXISTS analytics.etf_sentiment_snapshots (
  asset_id                bigint NOT NULL,
  as_of                   timestamptz NOT NULL,
  window_hours            integer NOT NULL,
  model                   text NOT NULL,
  rules_version           text NOT NULL,
  prompt_version          text NOT NULL,
  map_version             text NOT NULL,
  constituents            integer NOT NULL,   -- mapped stocks
  covered                 integer NOT NULL,   -- mapped stocks with scored documents
  coverage_share          double precision NOT NULL,
  document_count          integer NOT NULL,
  tone_mean               double precision,   -- equal-weighted over covered stocks
  fact_perception_gap     double precision,
  management_tone_mean    double precision,
  qa_pressure_mean        double precision,
  replay_share            double precision,
  covered_symbols         jsonb NOT NULL,
  loaded_at               timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT etf_sentiment_snapshots_pk
    PRIMARY KEY (asset_id, as_of, window_hours, model, rules_version, prompt_version, map_version),
  CONSTRAINT etf_sentiment_snapshots_asset_fk
    FOREIGN KEY (asset_id) REFERENCES staging.assets(asset_id),
  CONSTRAINT etf_sentiment_coverage CHECK (covered <= constituents)
);

-- Opt-in, the most complete view: the event view plus the ETF rollup available by 16:00
-- New York, of the pinned version, no older than its window.
CREATE OR REPLACE VIEW analytics.v_training_dataset_with_etf_sentiment AS
SELECT
  r.*,
  e.as_of               AS etf_sentiment_as_of,
  e.tone_mean           AS etf_sentiment_tone_mean,
  e.fact_perception_gap AS etf_sentiment_fact_perception_gap,
  e.management_tone_mean AS etf_sentiment_management_tone,
  e.qa_pressure_mean    AS etf_sentiment_qa_pressure,
  e.covered             AS etf_sentiment_covered,
  e.coverage_share      AS etf_sentiment_coverage_share,
  e.replay_share        AS etf_sentiment_replay_share
FROM analytics.v_training_dataset_with_events r
CROSS JOIN analytics.sentiment_feature_set v
LEFT JOIN LATERAL (
  SELECT * FROM analytics.etf_sentiment_snapshots x
  WHERE x.asset_id = r.asset_id AND x.model = v.model AND x.rules_version = v.rules_version
    AND x.prompt_version = v.prompt_version AND x.window_hours = v.window_hours
    AND x.as_of <= ((r.trading_date + time '16:00') AT TIME ZONE 'America/New_York')
    AND x.as_of > ((r.trading_date + time '16:00') AT TIME ZONE 'America/New_York')
                  - make_interval(hours => v.window_hours)
  ORDER BY x.as_of DESC LIMIT 1
) e ON true;

COMMIT;
