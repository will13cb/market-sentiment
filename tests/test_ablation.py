"""Ablation harness on synthetic labels: scoring, the dictionary baseline, the combined call."""

import json
import subprocess
import sys

from market_sentiment import ablation
from market_sentiment.llm import BedrockAgentModel
from market_sentiment.models import Document

from .conftest import ROOT, doc
from .test_models_and_llm import FakeClient


def test_macro_f1_and_score():
    assert ablation.macro_f1([("a", "a"), ("b", "b")]) == 1.0
    assert ablation.macro_f1([("a", "b"), ("b", "a")]) == 0.0
    labels = [{"document_id": "d1", "symbol": "AAPL", "labels": {"direction": "positive"}},
              {"document_id": "d2", "symbol": "AAPL", "labels": {"direction": "negative"}}]
    preds = {"d1|AAPL": {"event": {"direction": "positive"}},
             "d2|AAPL": {"event": {"direction": "positive"}}}
    assert ablation.score(labels, preds)["event.direction"] == {
        "n": 2, "accuracy": 0.5, "macro_f1": round((2 / 3 + 0) / 2, 3)}


def test_lm_dictionary_direction(tmp_path):
    csv = tmp_path / "lm.csv"
    csv.write_text("Word,Positive,Negative\nGAIN,2009,0\nSTRONG,2009,0\nLOSS,0,2009\n")
    lists = ablation.load_lm(csv)
    assert ablation.lm_direction("Strong gain this quarter", lists) == "positive"
    assert ablation.lm_direction("A loss", lists) == "negative"
    assert ablation.lm_direction("Nothing here", lists) == "neutral"


def test_combined_call_returns_every_feature(store):
    d = Document.model_validate(doc())
    quote = "Apple reported strong revenue growth."
    reply = {"event": {"event_type": "earnings", "direction": "positive", "magnitude": "medium",
                       "orientation": "reported", "quote": quote},
             "fact": {"claim_status": "confirmed_fact", "hedging": "none", "quote": quote},
             "crowd": {"emotion": "optimism", "intensity": "low", "sarcasm": False,
                       "quote": quote},
             "relevance": {"relevance": "primary", "stance": "neutral", "quote": quote}}
    m = BedrockAgentModel(store, client=FakeClient([json.dumps(reply)] * 3))
    out = ablation.combined(m, d, "AAPL", samples=3)
    assert out["event"]["direction"] == "positive" and out["relevance"]["relevance"] == "primary"
    prompt = m.client.calls[0]["messages"][0]["content"][0]["text"]
    assert '"event": an object with' in prompt and '"relevance": an object with' in prompt


def test_refuses_without_labels(tmp_path):
    (tmp_path / "labels.jsonl").write_text(json.dumps(
        {"document_id": "d", "symbol": "AAPL", "labels": {"direction": None}}) + "\n")
    (tmp_path / "docs.jsonl").write_text(json.dumps(doc("d")) + "\n")
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "ablation.py"), "--labels",
                           str(tmp_path / "labels.jsonl"), "--documents",
                           str(tmp_path / "docs.jsonl")], capture_output=True, text=True)
    assert proc.returncode == 2 and "no hand-labelled lines" in proc.stderr
