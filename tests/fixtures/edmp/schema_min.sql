-- Minimal excerpt of will13cb/edmp_engine sql/00_schema.sql and sql/50_training_dataset.sql
-- (commit d7e2fe2): only what the sentiment tables and the opt-in view touch.
-- Keep in step with EDMP when its staging.assets or v_training_dataset change.
CREATE SCHEMA IF NOT EXISTS staging;
CREATE SCHEMA IF NOT EXISTS analytics;
CREATE TABLE staging.assets (
  asset_id bigserial PRIMARY KEY, symbol text NOT NULL UNIQUE, name text, asset_type text,
  currency text, exchange text, active boolean NOT NULL DEFAULT true,
  first_seen_at timestamptz DEFAULT now(), last_seen_at timestamptz DEFAULT now());
CREATE TABLE analytics.features_daily (
  asset_id bigint NOT NULL REFERENCES staging.assets(asset_id), trading_date date NOT NULL,
  ret_1d double precision, logret_1d double precision, vol_20d double precision,
  mom_5d double precision, mom_20d double precision, drawdown_60d double precision,
  PRIMARY KEY (asset_id, trading_date));
CREATE TABLE analytics.labels_daily (
  asset_id bigint NOT NULL REFERENCES staging.assets(asset_id), trading_date date NOT NULL,
  ret_fwd_1d double precision, abs_ret_fwd_1d double precision, y_up_next_day boolean,
  y_large_move_next boolean, PRIMARY KEY (asset_id, trading_date));
CREATE VIEW analytics.v_training_dataset AS
SELECT f.asset_id, a.symbol, f.trading_date, f.ret_1d, f.logret_1d, f.vol_20d, f.mom_5d,
       f.mom_20d, f.drawdown_60d, l.ret_fwd_1d, l.abs_ret_fwd_1d, l.y_up_next_day,
       l.y_large_move_next
FROM analytics.features_daily f
JOIN analytics.labels_daily l ON l.asset_id = f.asset_id AND l.trading_date = f.trading_date
JOIN staging.assets a ON a.asset_id = f.asset_id;
