-- Apply to an existing EDMP warehouse. Additive: baseline tables/views are untouched.
BEGIN;
CREATE TABLE IF NOT EXISTS analytics.sentiment_features (
  asset_id bigint NOT NULL REFERENCES staging.assets(asset_id),
  schema_version text NOT NULL CHECK (schema_version = '1'),
  trading_date date NOT NULL,
  as_of timestamptz NOT NULL,
  window_hours integer NOT NULL CHECK (window_hours > 0),
  scorer text NOT NULL,
  sentiment_mean double precision CHECK (sentiment_mean BETWEEN -1 AND 1),
  sentiment_std double precision CHECK (sentiment_std BETWEEN 0 AND 1),
  sentiment_positive_share double precision CHECK (sentiment_positive_share BETWEEN 0 AND 1),
  sentiment_negative_share double precision CHECK (sentiment_negative_share BETWEEN 0 AND 1),
  sentiment_document_count integer NOT NULL CHECK (sentiment_document_count >= 0),
  PRIMARY KEY (asset_id, trading_date, as_of, window_hours, scorer),
  CHECK (trading_date = (as_of AT TIME ZONE 'America/New_York')::date),
  CHECK (
    (sentiment_document_count = 0 AND sentiment_mean IS NULL AND sentiment_std IS NULL
      AND sentiment_positive_share IS NULL AND sentiment_negative_share IS NULL)
    OR (sentiment_document_count > 0 AND sentiment_mean IS NOT NULL AND sentiment_std IS NOT NULL
      AND sentiment_positive_share IS NOT NULL AND sentiment_negative_share IS NOT NULL)
  )
);
COMMIT;
