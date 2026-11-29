-- market-sentiment -> EDMP: event-intelligence features (ADR 0022). Apply after 001/002.
-- One row per stock and cutoff, from the agents' event registry. Like the other sentiment
-- tables it never creates assets: rows load only for symbols in staging.assets.

BEGIN;

CREATE TABLE IF NOT EXISTS analytics.agent_event_features (
  asset_id             bigint NOT NULL,
  as_of                timestamptz NOT NULL,
  window_hours         integer NOT NULL,
  taxonomy_version     text NOT NULL,
  events               integer NOT NULL,   -- events first seen inside the window
  new_events           integer NOT NULL,   -- first seen at this cutoff
  accepted_events      integer NOT NULL,   -- passed the critic
  claims               integer NOT NULL,
  claims_supported     integer NOT NULL,   -- matched by an official filing or transcript
  claims_contradicted  integer NOT NULL,
  claims_not_found     integer NOT NULL,
  claims_unverified    integer NOT NULL,   -- the verifier did not finish (no check ran)
  class_counts         jsonb NOT NULL,     -- events per taxonomy class
  loaded_at            timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT agent_event_features_pk PRIMARY KEY (asset_id, as_of, window_hours, taxonomy_version),
  CONSTRAINT agent_event_features_asset_fk
    FOREIGN KEY (asset_id) REFERENCES staging.assets(asset_id),
  CONSTRAINT agent_event_features_claims
    CHECK (claims_supported + claims_contradicted + claims_not_found + claims_unverified
           = claims)
);

-- Opt-in: the sentiment view plus the latest event features available by 16:00 New York.
CREATE OR REPLACE VIEW analytics.v_training_dataset_with_events AS
SELECT
  r.*,
  e.as_of               AS events_as_of,
  e.events              AS events_in_window,
  e.new_events          AS events_new,
  e.accepted_events     AS events_accepted,
  e.claims_supported    AS events_claims_supported,
  e.claims_contradicted AS events_claims_contradicted,
  e.class_counts        AS events_class_counts
FROM analytics.v_training_dataset_with_sentiment r
LEFT JOIN LATERAL (
  SELECT * FROM analytics.agent_event_features x
  WHERE x.asset_id = r.asset_id
    AND x.as_of <= ((r.trading_date + time '16:00') AT TIME ZONE 'America/New_York')
  ORDER BY x.as_of DESC LIMIT 1
) e ON true;

COMMIT;
