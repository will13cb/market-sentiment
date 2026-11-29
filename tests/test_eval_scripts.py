"""The evaluation scripts: deterministic sampling and the agreement report."""

import json
import subprocess
import sys

from .conftest import DAY1, ROOT, load


def test_sample_is_stratified_and_deterministic(tmp_path):
    out = [tmp_path / "a.jsonl", tmp_path / "b.jsonl"]
    for path in out:
        subprocess.run(
            [sys.executable, str(ROOT / "scripts/sample_eval_set.py"), "--documents",
             str(ROOT / "examples/documents.jsonl"), "--max", "10", "--output", str(path)],
            check=True, capture_output=True,
        )
    assert out[0].read_text() == out[1].read_text()
    rows = [json.loads(line) for line in out[0].read_text().splitlines()]
    assert len(rows) == 10
    assert {r["symbol"] for r in rows} == {"AAPL", "MSFT", "NVDA"}
    assert {r["source_type"] for r in rows} >= {"news", "social"}
    assert all(set(r["labels"]) >= {"direction", "story_key"} for r in rows)
    assert all(v is None for r in rows for v in r["labels"].values())


def test_agreement_report_on_a_stub_run(tmp_path):
    runs = tmp_path / "runs"
    subprocess.run(
        [sys.executable, "-m", "market_sentiment.cli", "--stub", "--samples", "2",
         "--input", str(ROOT / "examples/documents.jsonl"), "--symbols", "AAPL",
         "--as-of", DAY1.isoformat(), "--out-dir", str(runs), "--store",
         str(tmp_path / "s.sqlite")],
        check=True, capture_output=True,
    )
    by_id = {d["document_id"]: d for d in load("documents.jsonl")}
    labels = [
        {"document_id": "synthetic:wire-aapl-1", "symbol": "AAPL", "split": "tune",
         "labels": {"direction": "mixed", "story_key": "q4"}},
        {"document_id": "synthetic:portal-aapl-1", "symbol": "AAPL", "split": "tune",
         "labels": {"direction": "mixed", "story_key": "q4"}},
        {"document_id": "synthetic:blog-aapl-2", "symbol": "AAPL", "split": "held_out",
         "labels": {"direction": "negative", "story_key": "orders"}},
    ]
    assert all(row["document_id"] in by_id for row in labels)
    path = tmp_path / "labels.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in labels))
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts/agreement_report.py"), "--labels", str(path),
         "--runs", *[str(p) for p in runs.iterdir()], "--store", str(tmp_path / "s.sqlite")],
        check=True, capture_output=True, text=True,
    )
    report = proc.stdout
    assert "| `direction` | 3 |" in report
    assert "Document pairs compared: 3" in report
    assert "Total recorded Bedrock spend in the store: $0.0000" in report


def test_label_check_compares_fields_and_lists_disagreements():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "label_check", Path(__file__).resolve().parents[1] / "scripts" / "label_check.py")
    lc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lc)
    rows = [{"document_id": "d1", "symbol": "AAPL", "stratum": "news_full",
             "workflow": {"event": {"direction": "positive", "magnitude": "small", "quote": "a"}},
             "workflow_agreement": {"event.direction": 1.0},
             "reference": {"event": {"direction": "negative", "magnitude": "small", "quote": "b"}}}]
    table, dis = lc.compare(rows)
    assert table == {"event.direction": {"n": 1, "agreement": 0.0},
                     "event.magnitude": {"n": 1, "agreement": 1.0}}
    assert [(d["field"], d["workflow"], d["reference"], d["workflow_self_agreement"])
            for d in dis] == [("event.direction", "positive", "negative", 1.0)]
    assert lc.stratum({"symbol": "X", "source_type": "transcript", "text_kind": "full",
                       "document_id": "fool:X:2026-01-01:qa-2"}) == "call_qa"


def test_label_check_accuracy_after_the_owners_verdicts():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "label_check", Path(__file__).resolve().parents[1] / "scripts" / "label_check.py")
    lc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lc)
    def row(doc, ours, ref):
        return {"document_id": doc, "symbol": "X", "workflow": {"event": {"direction": ours}},
                "reference": {"event": {"direction": ref}}}
    rows = [row("a", "positive", "positive"), row("b", "positive", "neutral"),
            row("c", "negative", "neutral"), row("junk", "positive", "neutral")]
    verdicts = [{"document_id": "b", "symbol": "X", "field": "event.direction", "verdict": "W"},
                {"document_id": "c", "symbol": "X", "field": "event.direction", "verdict": "O"},
                {"document_id": "junk", "symbol": "X", "field": "event.direction",
                 "verdict": "N", "excluded": "placeholder"}]
    got = lc.accuracy(rows, verdicts)
    assert got["by_field"]["event.direction"] == {"n": 3, "workflow": 0.667, "reference": 0.667}
    assert got["excluded_documents"] == ["junk"]


def test_explain_story_follows_a_story_through_every_step(tmp_path):
    runs = tmp_path / "runs"
    subprocess.run(
        [sys.executable, "-m", "market_sentiment.cli", "--stub", "--samples", "2",
         "--input", str(ROOT / "examples/documents.jsonl"),
         "--events", str(ROOT / "examples/events.jsonl"), "--symbols", "AAPL",
         "--as-of", DAY1.isoformat(), "--out-dir", str(runs), "--store",
         str(tmp_path / "s.sqlite")],
        check=True, capture_output=True,
    )
    [folder] = [p for p in runs.iterdir() if p.is_dir()]
    out = subprocess.run(
        [sys.executable, str(ROOT / "scripts/explain_story.py"), str(folder), "--symbol", "AAPL"],
        check=True, capture_output=True, text=True).stdout
    assert "1. Grouping" in out and "4. Into the AAPL snapshot" in out
    assert "[LLM] event" in out and "[code] tone" in out and "routed to the `news`" in out
    assert "relation to" in out and "quote:" in out
    missing = subprocess.run(
        [sys.executable, str(ROOT / "scripts/explain_story.py"), str(folder), "--story", "x"],
        capture_output=True, text=True)
    assert missing.returncode == 2
