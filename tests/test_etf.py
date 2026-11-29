from market_sentiment import etf
from tests.test_edmp import stock

MAP = {"version": "map-t", "etfs": {"XLK": ["AAPL", "MSFT", "NVDA"], "XLE": ["XOM"]}}


def test_equal_weighted_over_covered_stocks_with_coverage():
    quiet = stock("MSFT").model_copy(update={"document_count": 0, "tone_mean": None})
    nvda = stock("NVDA").model_copy(update={"tone_mean": -0.1, "qa_pressure_mean": None})
    [row] = etf.rollup([(stock("AAPL"), "v"), (quiet, "v"), (nvda, "v")], MAP)
    assert row["symbol"] == "XLK" and row["covered"] == 2 and row["constituents"] == 3
    assert row["tone_mean"] == 0.2 and row["qa_pressure_mean"] == 0.67  # nulls skipped
    assert row["covered_symbols"] == ["AAPL", "NVDA"] and row["document_count"] == 6
    assert row["coverage_share"] == 0.666667 and row["map_version"] == "map-t"


def test_no_mapped_stock_no_row_and_no_news_is_null_not_zero():
    quiet = stock("XOM").model_copy(update={"document_count": 0, "tone_mean": None})
    [row] = etf.rollup([(quiet, "v")], MAP)
    assert row["symbol"] == "XLE" and row["tone_mean"] is None and row["covered"] == 0
    assert etf.rollup([(stock("JPM"), "v")], MAP) == []


def test_versions_are_never_mixed():
    rows = etf.rollup([(stock("AAPL"), "v1"), (stock("MSFT"), "v2")], MAP)
    assert sorted((r["prompt_version"], r["covered"]) for r in rows) == [("v1", 1), ("v2", 1)]


def test_the_shipped_map_only_names_scored_stocks():
    import json
    universe = {c["ticker"] for c in json.loads(
        (etf.MAP_PATH.parent / "universe.json").read_text())["companies"]}
    assert {s for members in etf.load_map()["etfs"].values() for s in members} <= universe
