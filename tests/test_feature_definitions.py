"""rules-6 feature definitions: summaries feed events and relevance only; story- and
source-weighted tone; within-source gaps; per-kind Fed balance; Q&A timing; later-edit
check; vendor attention counts. Synthetic data only."""

import json
from datetime import UTC, datetime, timedelta

from market_sentiment import build_graph, rules
from market_sentiment.analytics import macro_snapshot, news_available
from market_sentiment.collect import news
from market_sentiment.collect.storage import LocalArchive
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
GOOD = "Apple reported strong revenue growth. Shares rose."
BAD = "Apple shares collapsed on weak guidance and a probe."


def run(documents, news_index=None):
    return build_graph(StubAgentModel()).invoke({
        "documents": documents, "events": [], "as_of": AS_OF, "window_hours": 24,
        "symbols": ["AAPL"], "history": [], "news_index": news_index or []})


def test_summaries_detect_events_but_never_score_tone():
    summary = doc("s1", text=BAD, text_kind="summary")
    assert rules.route(Document.model_validate(summary)) == "news_summary"
    result = run([doc("f1", text=GOOD), summary])
    by_id = {m.document_id: m for m in result["measurements"]}
    assert by_id["s1"].fact is None and by_id["s1"].crowd is None  # event + relevance only
    [snap] = result["results"]
    assert snap.document_count == 2 and snap.summary_document_count == 1
    assert sum(snap.event_type_counts.values()) == 2  # the summary's event is counted
    assert snap.tone_mean_documents == round(by_id["f1"].tone, 6)  # the negative summary is ignored
    assert snap.perceived_tone is None or snap.perceived_tone >= 0


def test_tone_is_per_story_and_per_source():
    call = [doc(f"fool:AAPL:2026-11-09:prepared-{i}", source="motley-fool-transcript",
                source_type="transcript", text=GOOD, event_ids=["call:AAPL:2026-11-09"])
            for i in range(1, 6)]
    result = run([*call, doc("n1", text=BAD)])
    [snap] = result["results"]
    stories = [s for s in result["stories"] if s.symbol == "AAPL"]
    assert len(stories) == 2  # the five call sections are one story
    # Story-weighted: the call counts once, not five times.
    assert snap.tone_mean == round(sum(s.tone_mean for s in stories) / 2, 6)
    assert snap.tone_mean_documents > snap.tone_mean
    assert set(snap.source_tone) == {"call_prepared", "news"}


def test_within_source_gaps():
    qa = doc("fool:AAPL:2026-11-09:qa-1", source="motley-fool-transcript", text=BAD,
             source_type="transcript")
    prepared = doc("fool:AAPL:2026-11-09:prepared-1", source="motley-fool-transcript",
                   text=GOOD, source_type="transcript")
    [snap] = run([qa, prepared])["results"]
    assert snap.call_prepared_qa_gap is not None and snap.call_prepared_qa_gap < 0


def test_fed_balance_counts_each_kind_once():
    def m(kind, stance, i):
        return MacroMeasurement(
            document_id=f"fed:{kind}:20261028:part-{i}", symbol="FED", kind=kind, source="f",
            available_at=AS_OF, text_sha256="x", event_ids=[], model="m", prompt_version="p",
            policy_stance=PolicyStanceFeatures(stance=stance, magnitude="large", quote="q"),
            policy_focus=PolicyFocusFeatures(focus="inflation", quote="q"),
            policy_guidance=PolicyGuidanceFeatures(path="holding", certainty="high", quote="q"),
            stance_score=rules.stance_score(stance, "large"))

    sections = [m("statement", "neutral", 1)] + [m("presconf", "hawkish", i) for i in range(5)]
    snap = macro_snapshot("FED", AS_OF, 24, "m", sections, [])
    assert snap.stance_balance == 0.5  # (0 + 1) / 2
    assert snap.stance_balance_sections == round(5 / 6, 6)


def test_qa_is_public_after_the_prepared_remarks():
    base = {"published_at": "2026-11-09T22:59:00Z", "observed_at": "2026-11-09T22:59:00Z",
            "source": "motley-fool-transcript", "source_type": "transcript"}
    qa = Document.model_validate(doc("fool:AAPL:2026-11-09:qa-1", **base))
    prepared = Document.model_validate(doc("fool:AAPL:2026-11-09:prepared-1", **base))
    assert rules.available_at(qa) - rules.available_at(prepared) == timedelta(minutes=30)
    # At a cutoff one minute after the call starts, only the prepared remarks count.
    result = run([doc(qa.document_id, **base), doc(prepared.document_id, **base)])
    assert [m.document_id for m in result["measurements"]] == [prepared.document_id]


def test_later_edit_flag_keeps_a_page_out_of_tone():
    published = datetime(2026, 11, 2, tzinfo=UTC)
    assert rules.later_edit("Shares rose. (Updated Nov 20, 2026 with analyst comments.)", published)
    assert rules.later_edit("Correction: 2026-11-05: an earlier version misstated", published)
    assert not rules.later_edit("Updated Nov 2, 2026.", published)  # same day
    assert not rules.later_edit("The company will report on Dec 3, 2026.", published)  # no marker
    edited = doc("e1", text=GOOD + " Updated Nov 20, 2026 with analyst comments.",
                 published_at="2026-11-09T15:00:00Z")
    [snap] = run([edited, doc("n1", text=BAD)])["results"]
    assert snap.later_edit_flagged_count == 1 and snap.document_count == 2
    assert snap.tone_mean_documents < 0  # only the unflagged negative article is toned


def test_attention_from_the_vendor_index():
    index = [{"symbol": "AAPL", "source_id": f"finnhub:{i}",
              "published_at": (AS_OF - timedelta(hours=h)).isoformat()} for i, h in
             enumerate((1, 5, 23, 30))] + [{"symbol": "MSFT", "source_id": "finnhub:9",
                                            "published_at": AS_OF.isoformat()}]
    assert news_available(index, "AAPL", AS_OF, 24) == 3
    assert news_available([], "AAPL", AS_OF, 24) is None
    [snap] = run([doc()], news_index=index)["results"]
    assert snap.news_available_count == 3


class FakeApi:
    def __init__(self, items):
        self.items = items

    def get(self, url):
        return json.dumps(self.items).encode()


def test_news_index_records_ids_and_times_only(tmp_path):
    items = [{"id": i, "datetime": 1793803063 + i, "related": "AAPL", "headline": "h",
              "summary": "licensed summary text", "url": "u"} for i in range(3)]
    items.append({"id": 99, "datetime": 1793803063, "related": "MSFT"})
    window = (datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 11, 8, tzinfo=UTC))
    counts = news.index({"AAPL": [window]}, LocalArchive(tmp_path), FakeApi(items),
                        log=lambda _: None)
    assert counts == {"items": 3}
    [path] = list((tmp_path / "vendor_index").glob("*.jsonl"))
    rows = [json.loads(x) for x in path.read_text().splitlines()]
    assert {r["source_id"] for r in rows} == {"finnhub:0", "finnhub:1", "finnhub:2"}
    assert all(set(r) == {"symbol", "source_id", "published_at"} for r in rows)  # no text
