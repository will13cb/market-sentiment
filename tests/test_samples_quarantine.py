"""Repeated samples, order-effect vs noise classification, and quarantine."""

import subprocess
import sys

import pytest

from market_sentiment.llm import SampledModel, StubAgentModel, classify_order
from market_sentiment.models import Document
from market_sentiment.schemas import FEATURE_MODELS, Reading, RelationLabel, StoryGrouping

from .conftest import DAY1, ROOT, doc
from .test_graph_and_analytics import OrderSensitive, run


class Noisy(StubAgentModel):
    """Answers vary between samples, and depend on order too."""

    def relate(self, symbol, earlier, later, later_first, sample=0):
        labels = ["confirms", "contradicts", "adds_new"]
        return RelationLabel(relation=labels[(sample + later_first) % 3])

    def read(self, symbol, payload, story_ids, sample=0):
        first = payload["stories"][0]["story_id"]
        direction = ["bullish", "bearish", "neutral"][sample % 3]
        return Reading(direction=direction, confidence="low", key_driver_story_ids=[first])


class SplitVote(StubAgentModel):
    """Direction differs on one of three samples."""

    def extract(self, feature, document, symbol, sample=0):
        result = super().extract(feature, document, symbol, sample)
        if feature == "event":
            direction = "negative" if sample == 2 else "positive"
            result = result.model_copy(update={"direction": direction})
        return result


class FailsOn(StubAgentModel):
    """Gives no valid answer at one stage, as a model would after its retries."""

    def __init__(self, stage, document_id=None):
        self.stage, self.document_id = stage, document_id

    def extract(self, feature, document, symbol, sample=0):
        if self.stage == "extract" and document.document_id == self.document_id:
            raise ValueError("no valid answer after 3 attempts")
        return super().extract(feature, document, symbol, sample)

    def group(self, symbol, documents, together, sample=0):
        if self.stage == "group":
            raise ValueError("no valid grouping")
        return super().group(symbol, documents, together, sample)

    def read(self, symbol, payload, story_ids, sample=0):
        if self.stage == "read":
            raise ValueError("no valid reading")
        return super().read(symbol, payload, story_ids, sample)


def test_classify_order():
    assert classify_order("a", "a", False, False, 3) == "stable"
    assert classify_order("a", "b", True, True, 3) == "order_effect"
    assert classify_order("a", "b", True, False, 3) == "noise"
    assert classify_order("a", "b", True, True, 1) == "undetermined"


def test_majority_label_and_agreement():
    model = SampledModel(SplitVote(), samples=3)
    d = Document.model_validate(doc())
    labelled = model.extract("event", d, "AAPL")
    assert labelled.value.direction == "positive"
    assert labelled.agreement["event.direction"] == pytest.approx(2 / 3, abs=1e-6)
    assert labelled.agreement["event.event_type"] == 1.0
    assert isinstance(labelled.value, FEATURE_MODELS["event"])
    assert model.name == "stub-heuristic-1:samples-3"


def test_consistent_model_is_stable_with_full_agreement():
    result = run(samples=3)
    assert all(m.agreement and set(m.agreement.values()) == {1.0} for m in result["measurements"])
    judged = [g for g in result["groupings"] if g.method == "llm_both_orders"]
    assert judged and all(g.order_check == "stable" for g in judged)
    snaps = [s for s in result["results"] if s.document_count]
    assert all(s.label_agreement_mean == 1.0 and s.low_agreement_share == 0 for s in snaps)


def test_order_effect_vs_noise():
    order = run(model=OrderSensitive(), samples=3)
    llm = [r for r in order["relations"] if r.method == "llm_both_orders"]
    assert llm and all(r.order_check == "order_effect" and r.relation == "uncertain" for r in llm)
    assert {g.order_check for g in order["groupings"] if g.method == "llm_both_orders"} >= {
        "order_effect"}
    noisy = run(model=Noisy(), samples=3)
    llm = [r for r in noisy["relations"] if r.method == "llm_both_orders"]
    assert llm and all(r.order_check == "noise" for r in llm)
    read = [s for s in noisy["results"] if s.reading_order_check]
    assert read and all(s.reading_order_check in {"noise", "stable"} for s in read)


def test_extract_failure_is_quarantined_and_the_run_continues():
    result = run(model=FailsOn("extract", "synthetic:wire-aapl-1"))
    q = result["quarantined"]
    assert [(x.stage, x.document_ids) for x in q] == [("extract", ["synthetic:wire-aapl-1"])]
    assert all(m.document_id != "synthetic:wire-aapl-1" for m in result["measurements"])
    aapl = next(s for s in result["results"] if s.symbol == "AAPL")
    assert aapl.quarantined_count == 1 and aapl.document_count > 0
    with pytest.raises(ValueError):
        run(model=FailsOn("extract", "synthetic:wire-aapl-1"), strict=True)


def test_group_and_read_failures_are_quarantined():
    grouped = run(model=FailsOn("group"))
    failed = [g for g in grouped["groupings"] if g.method == "failed"]
    assert failed and all(all(len(x) == 1 for x in g.final) for g in failed)
    assert {q.stage for q in grouped["quarantined"]} == {"group"}
    read = run(model=FailsOn("read"))
    assert {q.stage for q in read["quarantined"]} == {"read"}
    assert all(s.reading is None for s in read["results"])


def test_cli_writes_quarantine_and_respects_samples(tmp_path):
    out, store = tmp_path / "runs", tmp_path / "store.sqlite"
    subprocess.run(
        [sys.executable, "-m", "market_sentiment.cli", "--stub", "--samples", "2",
         "--input", str(ROOT / "examples/documents.jsonl"), "--symbols", "AAPL",
         "--as-of", DAY1.isoformat(), "--out-dir", str(out), "--store", str(store)],
        check=True, capture_output=True, text=True,
    )
    day = out / "20261109T230000Z"
    assert (day / "quarantine.jsonl").exists()
    assert '"model":"stub-heuristic-1:samples-2"' in (day / "snapshots.jsonl").read_text()



def test_hard_linked_documents_are_one_unit_and_omissions_are_repaired():
    from market_sentiment import build_graph
    from market_sentiment.analytics import collapse_units, expand_units, repair_grouping
    from market_sentiment.models import Document

    from .conftest import doc

    call = [Document.model_validate(doc(f"fool:AAPL:d:prepared-{i}", event_ids=["call:x"]))
            for i in range(3)]
    other = Document.model_validate(doc("n1"))
    pairs = [(call[0].document_id, call[1].document_id),
             (call[1].document_id, call[2].document_id)]
    units, members = collapse_units([*call, other], pairs)
    assert len(units) == 2 and len(members[call[0].document_id]) == 3
    assert units[0].text.startswith("[Stands for 3 documents")
    assert expand_units([[call[0].document_id], ["n1"]], members) == [
        [d.document_id for d in call], ["n1"]]
    assert repair_grouping([["a"]], ["a", "b"]) == ([["a"], ["b"]], True)

    class Omits:  # a grouping agent that forgets one unit
        name = "omits"

        def __getattr__(self, attr):
            return getattr(StubAgentModel(), attr)

        def group(self, symbol, documents, together, sample=0):
            return StoryGrouping(stories=[[documents[0].document_id]])

    texts = [doc(f"n{i}", text=f"Apple story number {i} with revenue growth.") for i in range(3)]
    result = build_graph(Omits()).invoke({
        "documents": texts, "events": [], "as_of": DAY1, "window_hours": 24,
        "symbols": ["AAPL"], "history": []})
    [grouping] = [g for g in result["groupings"] if g.method == "llm_both_orders"]
    assert grouping.repaired and grouping.units == 3 and not result["quarantined"]
    assert sorted(i for g in grouping.final for i in g) == ["n0", "n1", "n2"]
