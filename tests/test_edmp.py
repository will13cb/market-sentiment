"""Run with TEST_DATABASE_URL pointing at an EMPTY disposable PostgreSQL database."""

import csv
import os
from datetime import datetime
from pathlib import Path

import pytest

from market_sentiment import build_graph
from market_sentiment.edmp import load_csv
from market_sentiment.models import FeatureRow
from market_sentiment.scorers import VaderScorer

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def connection():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("set TEST_DATABASE_URL to run PostgreSQL integration tests")
    psycopg = pytest.importorskip("psycopg")
    with psycopg.connect(url) as conn:
        # Mirrors the columns this adapter reads from EDMP. Roll back every test.
        conn.execute("CREATE SCHEMA staging; CREATE SCHEMA analytics")
        conn.execute(
            "CREATE TABLE staging.assets (asset_id bigint PRIMARY KEY, symbol text UNIQUE)"
        )
        conn.execute("INSERT INTO staging.assets VALUES (1, 'SPY'), (2, 'TLT')")
        conn.execute("""CREATE VIEW analytics.v_training_dataset AS
                     SELECT asset_id, symbol, DATE '2026-11-09' AS trading_date
                     FROM staging.assets""")
        conn.execute(
            (ROOT / "sql/001_sentiment.sql")
            .read_text()
            .replace("BEGIN;", "")
            .replace("COMMIT;", "")
        )
        conn.execute((ROOT / "sql/002_training_view.sql").read_text())
        yield conn
        conn.rollback()


def snapshot(path, symbols=("SPY", "TLT"), cutoff="2026-11-09T21:00:00Z", documents=None):
    state = build_graph(VaderScorer()).invoke(
        {
            "documents": documents or [],
            "symbols": list(symbols),
            "window_hours": 24,
            "as_of": datetime.fromisoformat(cutoff),
        }
    )
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(FeatureRow.model_fields))
        writer.writeheader()
        writer.writerows(row.model_dump(mode="json") for row in state["features"])


def test_load_is_idempotent_and_join_preserves_missing(connection, tmp_path):
    path = tmp_path / "features.csv"
    snapshot(path)
    assert load_csv(connection, path) == 2
    assert load_csv(connection, path) == 2
    assert (
        connection.execute("SELECT count(*) FROM analytics.sentiment_features").fetchone()[0] == 2
    )
    rows = connection.execute("""SELECT sentiment_document_count, sentiment_mean
                               FROM analytics.v_training_dataset_sentiment""").fetchall()
    assert rows == [(0, None), (0, None)]


def test_unknown_asset_rolls_back_entire_batch(connection, tmp_path):
    path = tmp_path / "features.csv"
    snapshot(path, symbols=("SPY", "UNKNOWN"))
    with pytest.raises(ValueError, match="Unknown EDMP"):
        load_csv(connection, path)
    assert (
        connection.execute("SELECT count(*) FROM analytics.sentiment_features").fetchone()[0] == 0
    )


def test_join_excludes_after_close_snapshot(connection, tmp_path):
    path = tmp_path / "features.csv"
    snapshot(path, cutoff="2026-11-09T21:01:00Z")
    load_csv(connection, path)
    rows = connection.execute(
        "SELECT sentiment_as_of FROM analytics.v_training_dataset_sentiment"
    ).fetchall()
    assert rows == [(None,), (None,)]


def test_join_selects_latest_snapshot_and_upsert_updates_values(connection, tmp_path):
    path = tmp_path / "features.csv"
    snapshot(path, cutoff="2026-11-09T20:00:00Z")
    load_csv(connection, path)
    snapshot(path)
    load_csv(connection, path)
    snapshot(
        path,
        documents=[
            {
                "document_id": "positive",
                "source": "test",
                "symbols": ["SPY"],
                "published_at": "2026-11-09T19:00:00Z",
                "observed_at": "2026-11-09T19:01:00Z",
                "text": "excellent profits and strong growth",
            }
        ],
    )
    load_csv(connection, path)
    rows = connection.execute("""SELECT symbol, sentiment_document_count, sentiment_mean,
                               sentiment_as_of FROM analytics.v_training_dataset_sentiment
                               ORDER BY symbol""").fetchall()
    assert len(rows) == 2
    assert rows[0][0:2] == ("SPY", 1)
    assert rows[0][2] > 0
    assert rows[0][3] == datetime.fromisoformat("2026-11-09T21:00:00Z")
    assert rows[1][0:3] == ("TLT", 0, None)
