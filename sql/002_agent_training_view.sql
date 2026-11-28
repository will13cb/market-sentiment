-- Opt-in training view: EDMP's analytics.v_training_dataset plus the latest sentiment
-- snapshots available at 16:00 New York time on each trading date (ADR 0017).
-- EDMP's own view is untouched. Snapshots must be from the version pinned in
-- analytics.sentiment_feature_set and no older than their window. Replay snapshots carry
-- replay_share > 0: they demonstrate the join, they are not backtest evidence.

BEGIN;

CREATE OR REPLACE VIEW analytics.v_training_dataset_with_sentiment AS
WITH rows AS (
  SELECT t.*,
         ((t.trading_date + time '16:00') AT TIME ZONE 'America/New_York') AS cutoff
  FROM analytics.v_training_dataset t
)
SELECT
  r.*,
  m.as_of                   AS fed_as_of,
  m.stance_balance          AS fed_stance_balance,
  m.statement_presser_gap   AS fed_statement_presser_gap,
  m.guidance_certainty_mean AS fed_guidance_certainty,
  m.replay_share            AS fed_replay_share,
  s.as_of                   AS sentiment_as_of,
  s.tone_mean               AS sentiment_tone_mean,
  s.fact_perception_gap     AS sentiment_fact_perception_gap,
  s.management_tone_mean    AS sentiment_management_tone,
  s.qa_pressure_mean        AS sentiment_qa_pressure,
  s.retail_news_gap         AS sentiment_retail_news_gap,
  s.sufficient              AS sentiment_sufficient,
  s.replay_share            AS sentiment_replay_share
FROM rows r
CROSS JOIN analytics.sentiment_feature_set v
LEFT JOIN LATERAL (
  SELECT * FROM analytics.macro_sentiment_snapshots x
  WHERE x.symbol = 'FED' AND x.model = v.model AND x.rules_version = v.rules_version
    AND x.prompt_version = v.prompt_version AND x.window_hours = v.window_hours
    AND x.as_of <= r.cutoff AND x.as_of > r.cutoff - make_interval(hours => v.window_hours)
  ORDER BY x.as_of DESC LIMIT 1
) m ON true
LEFT JOIN LATERAL (
  SELECT * FROM analytics.agent_sentiment_snapshots x
  WHERE x.asset_id = r.asset_id AND x.model = v.model AND x.rules_version = v.rules_version
    AND x.prompt_version = v.prompt_version AND x.window_hours = v.window_hours
    AND x.as_of <= r.cutoff AND x.as_of > r.cutoff - make_interval(hours => v.window_hours)
  ORDER BY x.as_of DESC LIMIT 1
) s ON true;

COMMIT;
