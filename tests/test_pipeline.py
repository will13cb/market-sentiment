import csv
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from market_sentiment import build_graph
from market_sentiment.models import Sentiment
from market_sentiment.scorers import VaderScorer

ROOT = Path(__file__).resolve().parents[1]
CUTOFF = datetime.fromisoformat("2026-11-09T21:00:00+00:00")


class FixedScorer:
    name = "test-v1"

    def score(self, document, symbol):
        return Sentiment(score={"positive": 0.8, "negative": -0.4}[document.text])


def doc(document_id="a", **kwargs):
    return (
        dict(
            document_id=document_id,
            text="positive",
            source="test",
            published_at="2026-11-09T15:00:00Z",
            observed_at="2026-11-09T15:01:00Z",
            symbols=["SPY"],
            event_ids=["event-1"],
        )
        | kwargs
    )


def run(documents, **kwargs):
    return build_graph(FixedScorer()).invoke(
        dict(documents=documents, as_of=CUTOFF, window_hours=24, symbols=["SPY", "TLT"]) | kwargs
    )


def test_aggregation_deduplication_and_no_coverage():
    result = run([doc(), doc(), doc("b", text="negative")])
    spy, tlt = result["features"]
    assert spy.sentiment_document_count == 2
    assert spy.sentiment_mean == pytest.approx(0.2)
    assert spy.sentiment_std == pytest.approx(0.6)
    assert spy.sentiment_positive_share == 0.5
    assert spy.sentiment_negative_share == 0.5
    assert tlt.sentiment_document_count == 0
    assert tlt.sentiment_mean is None
    assert result["scored"][0].document.event_ids == ["event-1"]


@pytest.mark.parametrize(
    "changes",
    [
        {"observed_at": "2026-11-09T21:00:01Z"},
        {"published_at": "2026-11-09T21:00:01Z"},
        {"published_at": "2026-11-08T20:59:00Z", "observed_at": "2026-11-08T21:00:00Z"},
    ],
)
def test_only_available_within_half_open_window(changes):
    assert run([doc(**changes)])["features"][0].sentiment_document_count == 0


def test_cutoff_inclusive_and_late_discovery_uses_observation_time():
    result = run([doc(published_at="2020-01-01T00:00:00Z", observed_at="2026-11-09T21:00:00Z")])
    assert result["features"][0].sentiment_document_count == 1


def test_conflicting_ids_rejected():
    with pytest.raises(ValueError, match="conflicting"):
        run([doc(), doc(text="negative")])


def test_naive_timestamp_rejected():
    with pytest.raises(ValidationError, match="timezone"):
        run([doc(observed_at="2026-11-09T15:00:00")])
    with pytest.raises(ValueError, match="timezone"):
        run([], as_of=datetime(2026, 11, 9))


@pytest.mark.parametrize("value", [float("nan"), float("inf"), 1.01, -1.01])
def test_invalid_model_score_rejected(value):
    with pytest.raises(ValidationError):
        Sentiment(score=value)


def test_explicit_symbols_only_and_normalization():
    result = run([doc(symbols=["spy", "SPY", "QQQ"])], symbols=["spy"])
    assert [item.symbol for item in result["scored"]] == ["SPY"]


def test_new_york_date_and_zero_window():
    assert (
        run([], as_of=datetime.fromisoformat("2026-11-10T01:00:00Z"))["features"][0].trading_date
        == "2026-11-09"
    )
    with pytest.raises(ValueError, match="positive"):
        run([], window_hours=0)


def test_scorer_failure_propagates():
    class Broken:
        name = "broken"

        def score(self, document, symbol):
            raise RuntimeError("provider unavailable")

    with pytest.raises(RuntimeError, match="provider unavailable"):
        build_graph(Broken()).invoke(
            dict(documents=[doc()], as_of=CUTOFF, window_hours=24, symbols=["SPY"])
        )


def test_vader_real_baseline():
    from market_sentiment.models import Document

    scorer = VaderScorer()
    assert (
        scorer.score(Document.model_validate(doc(text="excellent profits and growth")), "SPY").score
        > 0
    )
    assert (
        scorer.score(Document.model_validate(doc(text="terrible losses and fear")), "SPY").score < 0
    )


def test_cli_exports_features_and_traceable_evidence(tmp_path):
    csv_path, evidence_path = tmp_path / "features.csv", tmp_path / "evidence.jsonl"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "market_sentiment.cli",
            "--input",
            str(ROOT / "examples/documents.jsonl"),
            "--output",
            str(csv_path),
            "--evidence",
            str(evidence_path),
            "--as-of",
            CUTOFF.isoformat(),
            "--symbols",
            "AAPL",
            "MSFT",
            "NVDA",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    with csv_path.open() as handle:
        rows = {row["symbol"]: row for row in csv.DictReader(handle)}
    assert rows["AAPL"]["sentiment_document_count"] == "2"
    assert rows["MSFT"]["sentiment_document_count"] == "1"
    assert rows["NVDA"]["sentiment_mean"] == ""
    evidence = [json.loads(line) for line in evidence_path.read_text().splitlines()]
    assert len(evidence) == 3
    assert {row["document"]["document_id"] for row in evidence} == {"demo-1", "demo-2"}


def test_openai_adapter_with_stubbed_model():
    from market_sentiment.models import Document
    from market_sentiment.scorers import OpenAIScorer

    class StubModel:
        def invoke(self, messages):
            assert "Asset: SPY" in messages[1][1]
            assert "untrusted data" in messages[0][1]
            return Sentiment(score=0.3)

    scorer = OpenAIScorer.__new__(OpenAIScorer)
    scorer.model = StubModel()
    assert scorer.score(Document.model_validate(doc()), "SPY").score == 0.3
