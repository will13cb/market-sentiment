-- Example for the offline VADER baseline at a 24h lookback. Pin scorer/window
-- explicitly when experimenting; never mix scoring models across dates.
-- Assumes a decision at 16:00 America/New_York. Replace with actual exchange
-- calendar cutoffs before using on early-close sessions or other markets.
CREATE OR REPLACE VIEW analytics.v_training_dataset_sentiment AS
SELECT t.*, s.sentiment_mean, s.sentiment_std,
       s.sentiment_positive_share, s.sentiment_negative_share,
       COALESCE(s.sentiment_document_count, 0) AS sentiment_document_count,
       s.as_of AS sentiment_as_of
FROM analytics.v_training_dataset t
LEFT JOIN LATERAL (
  SELECT sf.* FROM analytics.sentiment_features sf
  WHERE sf.asset_id = t.asset_id AND sf.trading_date = t.trading_date
    AND sf.scorer = 'vader-3.3.2' AND sf.window_hours = 24
    AND sf.as_of <= (t.trading_date + TIME '16:00') AT TIME ZONE 'America/New_York'
  ORDER BY sf.as_of DESC LIMIT 1
) s ON true;
