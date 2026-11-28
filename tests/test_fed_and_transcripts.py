"""Transcript and Fed subgraphs, the macro snapshot, and peer/roundup relevance. Synthetic."""

import subprocess
import sys
from datetime import datetime, timedelta

from market_sentiment import build_graph, rules
from market_sentiment.analytics import macro_snapshot
from market_sentiment.llm import StubAgentModel
from market_sentiment.models import Document
from market_sentiment.schemas import (
    MacroMeasurement,
    PolicyFocusFeatures,
    PolicyGuidanceFeatures,
    PolicyStanceFeatures,
)

from .conftest import doc

AS_OF = datetime.fromisoformat("2026-11-09T23:00:00+00:00")

PREPARED = doc("company-ir:AAPL:2026-11-09:prepared-1", source="company-ir",
               source_type="transcript", section="prepared",
               text="CEO: Apple delivered record revenue and strong growth this quarter. "
                    "We are raising our guidance for next year.")
QA = doc("fool:AAPL:2026-11-09:qa-1", source="motley-fool-transcript", source_type="transcript",
         text="Analyst: Why are Apple margins falling, and are you worried about costs? "
              "CFO: Margins were affected by mix.")  # no section field: ID suffix decides
STATEMENT = doc("fed:statement:20261109", source="federal-reserve", source_type="fed",
                symbols=["FED"], event_ids=["fomc:2026-11-09"],
                text="Inflation remains elevated. The Committee decided to maintain the "
                     "target range.")
PRESSER = doc("fed:presconf:20261109", source="federal-reserve", source_type="fed",
              symbols=["FED"], event_ids=["fomc:2026-11-09"],
              text="We are prepared to lower the target range as the labor market is "
                   "softening and employment growth slows.")
ROUNDUP = doc("finnhub:9", source="yahoo",
              text="Stock Market Today: Dow rises as Apple and others gain. Apple shares rose.")


def run(documents, symbols=("AAPL",), macro_history=()):
    return build_graph(StubAgentModel()).invoke({
        "documents": documents, "events": [], "as_of": AS_OF, "window_hours": 24,
        "symbols": list(symbols), "history": [], "macro_history": list(macro_history),
    })


def test_routes():
    assert rules.route(Document.model_validate(PREPARED)) == "transcript_prepared"
    assert rules.route(Document.model_validate(QA)) == "transcript_qa"  # from the ID suffix
    assert rules.route(Document.model_validate(STATEMENT)) == "fed"
    assert rules.route(Document.model_validate(doc())) == "news"
    assert rules.fed_kind("fed:minutes:20261008:part-2") == "minutes"


def test_transcript_sections_get_their_own_specialists():
    result = run([PREPARED, QA])
    by_id = {m.document_id: m for m in result["measurements"]}
    prepared, qa = by_id[PREPARED["document_id"]], by_id[QA["document_id"]]
    assert prepared.section == "prepared" and prepared.management is not None
    assert prepared.qa_pressure is None and prepared.crowd is None
    assert prepared.management.guidance == "raised" and prepared.credibility == "company"
    assert qa.section == "qa" and qa.qa_pressure is not None and qa.management is None
    assert qa.qa_pressure.skepticism == "high" and qa.qa_pressure.topic == "margins"
    [snap] = result["results"]
    assert snap.transcript_document_count == 2
    assert snap.management_guidance_counts == {"raised": 1}
    assert snap.qa_pressure_mean == 1.0 and snap.qa_topic_counts == {"margins": 1}


def test_prepared_remarks_can_be_factual_but_qa_cannot():
    assert rules.is_factual("transcript", "confirmed_fact", "prepared")
    assert not rules.is_factual("transcript", "confirmed_fact", "qa")
    assert rules.is_factual("filing", "opinion") and not rules.is_factual("social",
                                                                         "confirmed_fact")


def test_fed_documents_reach_the_macro_snapshot_without_being_a_symbol():
    result = run([STATEMENT, PRESSER, doc()], symbols=("AAPL", "FED"))
    assert [s.symbol for s in result["results"]] == ["AAPL"]  # FED is not a stock
    assert not any(m.symbol == "FED" for m in result["measurements"])
    kinds = {m.kind: m for m in result["macro_measurements"]}
    assert kinds["statement"].policy_stance.stance == "hawkish"
    assert kinds["presconf"].policy_stance.stance == "dovish"
    [macro] = result["macro_snapshots"]
    assert macro.symbol == "FED" and macro.document_count == 2
    assert macro.meetings == ["fomc:2026-11-09"]
    assert macro.statement_presser_gap < 0  # the Chair sounded more dovish than the statement
    assert macro.stance_balance == 0.0 and macro.replay_share == 0.0
    assert all(s.symbol != "FED" for s in result["stories"])


def test_no_fed_documents_no_macro_snapshot():
    assert run([doc()])["macro_snapshots"] == []


def test_macro_change_over_time():
    def measured(stance, hours):
        return MacroMeasurement(
            document_id=f"fed:statement:{hours}", symbol="FED", kind="statement", source="f",
            available_at=AS_OF + timedelta(hours=hours), text_sha256="x", event_ids=[],
            model="m", prompt_version="p",
            policy_stance=PolicyStanceFeatures(stance=stance, magnitude="large", quote="q"),
            policy_focus=PolicyFocusFeatures(focus="inflation", quote="q"),
            policy_guidance=PolicyGuidanceFeatures(path="holding", certainty="high", quote="q"),
            stance_score=rules.stance_score(stance, "large"))

    first = macro_snapshot("FED", AS_OF, 24, "m", [measured("hawkish", 0)], [])
    second = macro_snapshot("FED", AS_OF + timedelta(days=42), 24, "m",
                            [measured("dovish", 1000)], [first])
    assert first.stance_balance == 1.0 and second.stance_balance == -1.0
    assert second.previous_as_of == AS_OF and second.stance_change == -2.0
    assert second.guidance_certainty_mean == 1.0


def test_roundups_are_counted_not_scored():
    [snap] = run([ROUNDUP, doc("b")])["results"]
    assert snap.roundup_count == 1 and snap.peer_count == 0
    assert snap.document_count == 1  # only the primary article is scored
    assert snap.off_target_news_share == 0.5


def test_retail_news_gap():
    post = doc("r1", source="reddit", source_type="social",
               text="AAPL is collapsing, terrible quarter, selling everything")
    [snap] = run([doc("n1"), post])["results"]
    assert snap.retail_news_gap is not None and snap.retail_news_gap < 0


def test_graph_has_the_new_subgraphs():
    mermaid = build_graph(StubAgentModel()).get_graph(xray=1).draw_mermaid()
    for name in ("transcript_prepared", "transcript_qa", "fed"):
        assert f"subgraph {name}" in mermaid
    assert "transcript_qa\\3aqa_pressure" in mermaid
    assert "transcript_qa\\3amanagement" not in mermaid


def test_cli_writes_macro_files(tmp_path):
    import json
    docs = tmp_path / "docs.jsonl"
    docs.write_text("".join(json.dumps(d) + "\n" for d in (STATEMENT, PRESSER, doc())))
    out = tmp_path / "runs"
    subprocess.run([sys.executable, "-m", "market_sentiment.cli", "--stub", "--input", str(docs),
                    "--symbols", "AAPL", "--out-dir", str(out), "--store",
                    str(tmp_path / "s.sqlite"), "--as-of", AS_OF.isoformat()],
                   check=True, capture_output=True, text=True)
    run_dir = out / "20261109T230000Z"
    [macro] = (run_dir / "macro_snapshots.jsonl").read_text().splitlines()
    assert json.loads(macro)["schema_version"] == "macro-2"
    assert len((run_dir / "macro_measurements.jsonl").read_text().splitlines()) == 2
