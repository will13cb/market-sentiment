"""EDMP loader against a real PostgreSQL. Skipped unless EDMP_TEST_DATABASE_URL is set (CI
runs a Postgres service). Each database test starts from a fresh copy of EDMP's tables."""

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from market_sentiment import edmp
from market_sentiment.schemas import AgentSnapshot, Coverage, MacroSnapshot

DSN = os.environ.get("EDMP_TEST_DATABASE_URL")
FIXTURE = Path(__file__).parent / "fixtures" / "edmp" / "schema_min.sql"
AS_OF = datetime(2026, 10, 29, 20, tzinfo=UTC)  # 16:00 New York on Oct 29


@pytest.fixture
def conn():
    if not DSN:
        pytest.skip("set EDMP_TEST_DATABASE_URL to run")
    psycopg = pytest.importorskip("psycopg")
    with psycopg.connect(DSN, autocommit=True) as c:
        c.execute("DROP SCHEMA IF EXISTS analytics CASCADE; DROP SCHEMA IF EXISTS staging CASCADE")
        c.execute(FIXTURE.read_text())
        edmp.apply_schema(c)
        c.execute("INSERT INTO staging.assets (symbol) VALUES ('SPY'), ('AAPL')")
        for symbol in ("SPY", "AAPL"):
            c.execute("INSERT INTO analytics.features_daily VALUES ((SELECT asset_id FROM "
                      "staging.assets WHERE symbol=%s), '2026-10-29', 0,0,0,0,0,0)", (symbol,))
            c.execute("INSERT INTO analytics.labels_daily VALUES ((SELECT asset_id FROM "
                      "staging.assets WHERE symbol=%s), '2026-10-29', 0.01,0.01,true,false)",
                      (symbol,))
        yield c


def macro(as_of=AS_OF, balance=0.5):
    return MacroSnapshot(symbol="FED", as_of=as_of, window_hours=168, model="m",
                         document_count=2, meetings=["fomc:2026-10-28"],
                         stance_counts={"hawkish": 2}, stance_balance=balance,
                         stance_balance_sections=balance,
                         stance_balance_by_kind={}, statement_presser_gap=0.67,
                         focus_counts={}, guidance_counts={}, guidance_certainty_mean=None,
                         previous_as_of=None, stance_change=None, replay_share=1.0,
                         label_agreement_mean=1.0, quarantined_count=0, rules_version="rules-5")


def stock(symbol="AAPL"):
    empty = dict(known_events_in_window=0, known_event_coverage=None, observed_stories=1,
                 estimated_total_stories=None, estimated_total_low=None,
                 estimated_total_high=None, story_coverage_estimate=None, source_breadth=None,
                 sufficient=True, insufficient_reasons=[], rules_version="rules-5")
    return AgentSnapshot(
        symbol=symbol, as_of=AS_OF, window_hours=168, model="m", document_count=3,
        mention_only_count=0, summary_document_count=0, later_edit_flagged_count=0,
        news_available_count=None, tone_mean_documents=0.5, source_tone={},
        news_fact_framing_gap=None, call_prepared_qa_gap=None, peer_count=0, roundup_count=0, off_target_news_share=None,
        flagged_count=0, promotion_flagged_count=0, story_count=1, tone_mean=0.5, tone_std=0,
        event_type_counts={}, event_type_tone={}, claim_status_shares={},
        heavy_hedging_share=None, social_document_count=0, social_engagement=0,
        crowd_emotion_counts={}, crowd_intensity_mean=None, sarcasm_share=None,
        stance_agreement=None, transcript_document_count=0, management_tone_counts={},
        management_guidance_counts={}, management_tone_mean=None, qa_pressure_mean=0.67,
        qa_topic_counts={}, retail_news_gap=None, factual_tone=None, perceived_tone=None,
        fact_perception_gap=-0.6, fact_perception_divergent=True, previous_as_of=None,
        tone_change=None, document_count_change=None, attention_change=None,
        new_event_types=None, quarantined_count=0, replay_share=1.0,
        label_agreement_mean=0.9, low_agreement_share=0.0, coverage=Coverage(**empty),
        reading=None, reading_order_stable=None)


def test_macro_loads_and_joins_every_asset_at_the_cutoff(conn):
    edmp.load(conn, [], [(macro(), "agents-v4")])
    edmp.pin(conn, "m", "rules-5", "agents-v4", 168)
    rows = conn.execute("SELECT symbol, fed_stance_balance, fed_statement_presser_gap, "
                        "sentiment_tone_mean FROM analytics.v_training_dataset_with_sentiment "
                        "ORDER BY symbol").fetchall()
    assert rows == [("AAPL", 0.5, 0.67, None), ("SPY", 0.5, 0.67, None)]


def test_snapshot_after_the_cutoff_is_not_joined(conn):
    late = datetime(2026, 10, 29, 20, 0, 1, tzinfo=UTC)  # one second after 16:00 New York
    edmp.load(conn, [], [(macro(as_of=late), "agents-v4")])
    edmp.pin(conn, "m", "rules-5", "agents-v4", 168)
    assert conn.execute("SELECT fed_stance_balance FROM analytics.v_training_dataset_with_"
                        "sentiment LIMIT 1").fetchone() == (None,)


def test_unknown_symbols_stop_the_load_and_load_nothing(conn):
    with pytest.raises(ValueError, match="MSFT"):
        edmp.load(conn, [(stock("AAPL"), "agents-v4"), (stock("MSFT"), "agents-v4")],
                  [(macro(), "agents-v4")])
    assert conn.execute("SELECT count(*) FROM analytics.macro_sentiment_snapshots").fetchone() == (0,)
    assert conn.execute("SELECT count(*) FROM staging.assets").fetchone() == (2,)  # none created
    assert edmp.load(conn, [(stock("MSFT"), "agents-v4")], [(macro(), "agents-v4")],
                     macro_only=True) == {"macro_snapshots": 1, "stock_snapshots": 0,
                                          "event_feature_rows": 0, "etf_rows": 0}


def test_stock_snapshots_join_their_asset_and_reload_is_idempotent(conn):
    for _ in range(2):
        edmp.load(conn, [(stock("AAPL"), "agents-v4")], [(macro(), "agents-v4")])
    edmp.pin(conn, "m", "rules-5", "agents-v4", 168)
    rows = dict(conn.execute("SELECT symbol, sentiment_qa_pressure FROM "
                             "analytics.v_training_dataset_with_sentiment").fetchall())
    assert rows == {"AAPL": 0.67, "SPY": None}
    assert conn.execute("SELECT count(*) FROM analytics.agent_sentiment_snapshots").fetchone() == (1,)
    stored = conn.execute("SELECT snapshot FROM analytics.agent_sentiment_snapshots").fetchone()[0]
    assert stored["schema_version"] == "agents-5"


def test_other_versions_are_not_joined(conn):
    edmp.load(conn, [], [(macro(), "agents-v3")])
    edmp.pin(conn, "m", "rules-5", "agents-v4", 168)
    assert conn.execute("SELECT fed_stance_balance FROM analytics.v_training_dataset_with_"
                        "sentiment LIMIT 1").fetchone() == (None,)


def test_read_runs_takes_the_prompt_version_from_the_run(tmp_path):
    folder = tmp_path / "20261029T200000Z"
    folder.mkdir()
    (folder / "macro_snapshots.jsonl").write_text(macro().model_dump_json() + "\n")
    (folder / "macro_measurements.jsonl").write_text(json.dumps({"prompt_version": "agents-v9"})
                                                     + "\n")
    stocks, macros = edmp.read_runs(tmp_path)
    assert stocks == [] and macros[0][1] == "agents-v9"


def test_event_features_join_their_asset(conn):
    row = {"symbol": "AAPL", "as_of": AS_OF.isoformat(), "window_hours": 168, "events": 3,
           "new_events": 1, "accepted_events": 2, "claims": 4, "claims_supported": 3,
           "claims_contradicted": 1, "claims_not_found": 0, "claims_unverified": 0,
           "class_counts": {"earnings_results": 2, "analyst_action": 1}}
    edmp.load(conn, [(stock("AAPL"), "agents-v4")], [(macro(), "agents-v4")], events=[row],
              taxonomy_version="tax-1")
    edmp.pin(conn, "m", "rules-5", "agents-v4", 168)
    rows = dict(conn.execute("SELECT symbol, events_claims_supported FROM "
                             "analytics.v_training_dataset_with_events").fetchall())
    assert rows == {"AAPL": 3, "SPY": None}
    with pytest.raises(ValueError, match="MSFT"):
        edmp.load(conn, [], [], events=[row | {"symbol": "MSFT"}], taxonomy_version="tax-1")


def test_etf_rollup_joins_the_etf_without_stock_assets(conn):
    from market_sentiment import etf
    msft = stock("MSFT").model_copy(update={"tone_mean": -0.5, "qa_pressure_mean": None})
    rows = etf.rollup([(stock("AAPL"), "agents-v4"), (msft, "agents-v4")],
                      {"version": "map-t", "etfs": {"SPY": ["AAPL", "MSFT", "NVDA"]}})
    assert edmp.load(conn, [(msft, "agents-v4")], [(macro(), "agents-v4")], etfs=rows,
                     no_stocks=True)["etf_rows"] == 1  # MSFT isn't an EDMP asset: not loaded
    edmp.pin(conn, "m", "rules-5", "agents-v4", 168)
    got = dict((r[0], r[1:]) for r in conn.execute(
        "SELECT symbol, etf_sentiment_tone_mean, etf_sentiment_covered, "
        "etf_sentiment_coverage_share, fed_stance_balance "
        "FROM analytics.v_training_dataset_with_etf_sentiment").fetchall())
    assert got == {"SPY": (0.0, 2, 0.666667, 0.5), "AAPL": (None, None, None, 0.5)}
