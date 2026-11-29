"""Event-intelligence agents: tools, code checks, the revise loop, registry, taxonomy."""

import json
import subprocess
import sys
from datetime import datetime

import pytest

from market_sentiment.agents import workflow
from market_sentiment.agents.schemas import Claim, EventRecord, Review, Sentence, Verdict
from market_sentiment.agents.tools import ArchiveTools, numbers_in, value_in
from market_sentiment.models import Document

from .conftest import ROOT, doc

AS_OF = datetime.fromisoformat("2026-11-09T23:00:00+00:00")
NEWS = doc("n1", text="Apple reported revenue of $114.5 billion, up 12%. Shares rose.")
FILING = doc("sec:1:ex-99-1", source="sec-8k-exhibit", source_type="filing",
             text="The Company posted quarterly revenue of $114.5 billion, up 12 percent.")
LATER = doc("n2", text="Apple revenue story published after the cutoff.",
            published_at="2026-11-10T15:00:00Z", observed_at="2026-11-10T15:00:00Z")
DOCS = [Document.model_validate(d) for d in (NEWS, FILING, LATER)]
TAXONOMY = workflow.load_taxonomy()


def tools():
    t = ArchiveTools(DOCS, "AAPL", AS_OF)
    t.read("n1")
    t.read("sec:1:ex-99-1")
    return t


def record(**kw):
    base = dict(event_class="earnings_results", title="Apple Q4 results",
                summary=[Sentence(text="Apple reported revenue of $114.5 billion.",
                                  document_id="n1", quote="Apple reported revenue of $114.5 billion")],
                claims=[Claim(metric="revenue", value=114.5, unit="usd_billion", document_id="n1",
                              quote="Apple reported revenue of $114.5 billion, up 12%.")])
    return EventRecord(**(base | kw))


def test_retrieval_is_point_in_time():
    t = ArchiveTools(DOCS, "AAPL", AS_OF)
    assert {r["document_id"] for r in t.search("Apple revenue")} == {"n1", "sec:1:ex-99-1"}
    assert "error" in t.read("n2")  # published after the cutoff: invisible
    assert t.is_official("sec:1:ex-99-1") and not t.is_official("n1")


def test_numbers():
    assert numbers_in("revenue of $114.5 billion, up 12% and 1,250 units") == [114.5, 12.0, 1250.0]
    assert value_in(114.5, "$114.5 billion") and not value_in(115.5, "$114.5 billion")


def test_code_checks_catch_bad_citations_quotes_and_values():
    t = tools()
    assert workflow.check_record(record(), t, TAXONOMY) == []
    bad = record(summary=[Sentence(text="x", document_id="n2", quote="not read")],
                 claims=[Claim(metric="revenue", value=999, unit="usd_billion", document_id="n1",
                               quote="Apple reported revenue of $114.5 billion, up 12%.")],
                 event_class="made_up")
    problems = " | ".join(workflow.check_record(bad, t, TAXONOMY))
    assert "unknown event_class" in problems and "was not read" in problems
    assert "value 999 is not in its quote" in problems
    assert workflow.check_record(record(event_class="unclassified"), t, TAXONOMY) == [
        "unclassified needs a proposed_class"]


def test_verdicts_need_official_evidence():
    t, r = tools(), record()
    ok = [Verdict(claim_index=0, verdict="supported", document_id="sec:1:ex-99-1",
                  quote="The Company posted quarterly revenue of $114.5 billion")]
    assert workflow.check_verdicts(ok, r, t) == []
    news_cited = [Verdict(claim_index=0, verdict="supported", document_id="n1",
                          quote="Apple reported revenue of $114.5 billion")]
    assert "official document" in workflow.check_verdicts(news_cited, r, t)[0]
    no_value = [Verdict(claim_index=0, verdict="supported", document_id="sec:1:ex-99-1",
                        quote="up 12 percent")]
    assert "lacks the value" in workflow.check_verdicts(no_value, r, t)[0]


class Scripted:
    """Native tool calls: the analyst first submits a record citing an unread document
    (rejected by the code checks and returned as a tool error), then reads and submits a
    good one; the verifier reads the filing and submits; the critic asks for one revision,
    then accepts."""

    def __init__(self):
        self.critic_calls = 0
        self.analyst_finishes = 0
        self.rejections = []

    def ask(self, task, prompt, schema, check=None):
        self.critic_calls += 1
        if self.critic_calls == 1:
            return Review(verdict="revise", issues=[{"target": "summary",
                                                      "problem": "missing_key_fact"}])
        return Review(verdict="accept", issues=[])

    def act(self, task, messages, tools):
        names = [t["toolSpec"]["name"] for t in tools]
        assert names == (["find", "search", "read", "finish"] if task == "agent:verifier"
                         else ["search", "read", "finish"])
        results = [b["toolResult"] for m in messages if m["role"] == "user"
                   for b in m["content"] if "toolResult" in b]
        self.rejections += [r["content"][0]["json"]["error"] for r in results
                            if r["status"] == "error"]
        n = len(messages)
        if task == "agent:analyst":
            if not results:  # submit too early: cites a document not read yet
                return {"id": f"a{n}", "name": "finish", "input": record().model_dump()}
            if not any("text" in r["content"][0]["json"] for r in results):
                return {"id": f"a{n}", "name": "read", "input": {"document_id": "n1"}}
            self.analyst_finishes += 1
            assert ("REVISION" in messages[0]["content"][0]["text"]) == (self.analyst_finishes == 2)
            return {"id": f"a{n}", "name": "finish", "input": record().model_dump()}
        if not results:
            return {"id": f"v{n}", "name": "read", "input": {"document_id": "sec:1:ex-99-1"}}
        return {"id": f"v{n}", "name": "finish", "input": {"verdicts": [
            {"claim_index": 0, "verdict": "supported", "document_id": "sec:1:ex-99-1",
             "quote": "The Company posted quarterly revenue of $114.5 billion"}]}}


def test_critic_sends_the_record_back_once_then_accepts():
    model = Scripted()
    graph = workflow.build_workflow(model, DOCS, TAXONOMY)
    out = graph.invoke({"symbol": "AAPL", "as_of": AS_OF,
                        "stories": [{"story_id": "s1", "document_ids": ["n1", "sec:1:ex-99-1"]}]})
    [r] = out["results"]
    assert r["accepted"] and r["revisions"] == 1 and model.analyst_finishes == 2
    assert r["verdicts"][0]["verdict"] == "supported"
    assert any("was not read" in e for e in model.rejections)  # code checks pushed back
    registry = {}
    workflow.update_registry(registry, "AAPL", AS_OF, out["results"], "tax-1")
    f = workflow.features(registry, "AAPL", AS_OF, 168)
    assert f["events"] == 1 and f["claims_supported"] == 1 and f["new_events"] == 1
    later = datetime.fromisoformat("2026-11-10T23:00:00+00:00")
    workflow.update_registry(registry, "AAPL", later, out["results"], "tax-1")
    [entry] = registry.values()
    assert entry["version"] == 2 and entry["first_seen"] == AS_OF.isoformat()


def test_steward_proposals_need_human_approval(tmp_path):
    class Steward:
        def ask(self, task, prompt, schema, check=None):
            return schema.model_validate({"proposals": [
                {"id": "store_closures", "name": "Store closures",
                 "definition": "The company closes or opens retail stores.",
                 "example_event_ids": ["e1", "e2"]},
                {"id": "earnings_results", "name": "dup", "definition": "An existing class id.",
                 "example_event_ids": ["e1", "e2"]}]})

    registry = {e: {"event_id": e, "record": {"event_class": "unclassified",
                                               "proposed_class": "store_closure", "title": e}}
                for e in ("e1", "e2")}
    proposals = workflow.steward(Steward(), registry, TAXONOMY)
    assert [p["id"] for p in proposals] == ["store_closures"]  # existing ids are refused
    assert proposals[0]["status"] == "pending"
    path = tmp_path / "taxonomy.json"
    path.write_text(json.dumps(TAXONOMY))
    updated = workflow.approve(proposals[0], path)
    assert updated["version"] == "tax-2" and updated["classes"][-1]["id"] == "store_closures"


@pytest.mark.parametrize("stub", [True])
def test_cli_runs_offline_over_a_scoring_run(tmp_path, stub):
    runs = tmp_path / "runs"
    subprocess.run([sys.executable, "-m", "market_sentiment.cli", "--stub", "--input",
                    str(ROOT / "examples/documents.jsonl"), "--symbols", "AAPL", "MSFT",
                    "--out-dir", str(runs), "--store", str(tmp_path / "s.sqlite"),
                    "--as-of", "2026-11-09T23:00:00Z", "2026-11-10T23:00:00Z"],
                   check=True, capture_output=True)
    proc = subprocess.run([sys.executable, "-m", "market_sentiment.agents.cli", "run",
                           "--run-dir", str(runs), "--input", str(ROOT / "examples/documents.jsonl"),
                           "--symbols", "AAPL", "MSFT", "--stub"],
                          check=True, capture_output=True, text=True)
    summary = json.loads(proc.stdout.strip().splitlines()[-1])
    assert summary["events"] > 0 and summary["failed"] == 0
    feats = [json.loads(x) for x in (runs / "events/features.jsonl").read_text().splitlines()]
    assert {f["symbol"] for f in feats} == {"AAPL", "MSFT"} and len(feats) == 4


def test_agent_eval_perturbations_are_in_memory_only():
    import importlib.util
    spec = importlib.util.spec_from_file_location("agent_eval", ROOT / "scripts" / "agent_eval.py")
    ev = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ev)
    r = record()
    altered = ev.altered_claim(r, 0)
    assert altered.claims[0].value == round(114.5 * 1.15, 4) and r.claims[0].value == 114.5
    planted = ev.planted_sentence(r, 1)
    assert planted.summary[-1].text.startswith("The company also announced")
    assert planted.summary[-1].quote == r.summary[0].quote and len(r.summary) == 1


def test_verdict_issues_go_to_the_verifier():
    class VerdictCritic(Scripted):  # disputes verdicts once, then accepts
        def ask(self, task, prompt, schema, check=None):
            self.critic_calls += 1
            return Review(verdict="accept", issues=[]) if self.critic_calls > 1 else Review(
                verdict="revise", issues=[{"target": "claim", "index": 0,
                                           "problem": "bad_verdict"}])

    model = VerdictCritic()
    out = workflow.build_workflow(model, DOCS, TAXONOMY).invoke(
        {"symbol": "AAPL", "as_of": AS_OF,
         "stories": [{"story_id": "s1", "document_ids": ["n1", "sec:1:ex-99-1"]}]})
    [r] = out["results"]
    assert r["accepted"] and model.analyst_finishes == 1  # the analyst was not asked again


def test_quotes_match_across_typographic_spaces_and_dashes():
    from market_sentiment.llm import quote_in_text
    text = "Apple reported revenue of $114.5 billion, up 12% year-over-year."
    assert quote_in_text("revenue of $114.5 billion, up 12% year‑over‑year", text)
    assert not quote_in_text("revenue of $120 billion driven by a new acquisition", text)
    review = Review.model_validate({"verdict": "revise", "issues": [
        {"target": "summary", "problem": "unsupported"}] * 9})  # no index, more than 6 issues
    assert review.issues[0].index is None and len(review.issues) == 9


def test_verifier_sees_official_documents_of_any_age_but_news_only_in_the_window():
    old_filing = Document.model_validate(doc(
        "sec:0:ex-99-1", source="sec-8k-exhibit", source_type="filing",
        text="Prior quarter revenue of $90.0 billion.", published_at="2026-09-01T20:00:00Z",
        observed_at="2026-09-01T20:00:00Z"))
    old_news = Document.model_validate(doc("n0", text="Old Apple story.",
                                           published_at="2026-09-01T20:00:00Z",
                                           observed_at="2026-09-01T20:00:00Z"))
    docs = [*DOCS, old_filing, old_news]
    windowed = ArchiveTools(docs, "AAPL", AS_OF, 168)
    verifier = ArchiveTools(docs, "AAPL", AS_OF, 168, official_any_age=True)
    assert "sec:0:ex-99-1" not in windowed.docs and "sec:0:ex-99-1" in verifier.docs
    assert "n0" not in verifier.docs and "n2" not in verifier.docs  # old news, future news
    listing = verifier.official_listing()
    assert [x["document_id"] for x in listing] == ["sec:1:ex-99-1", "sec:0:ex-99-1"]  # newest first


def test_find_returns_quotable_official_sentences_and_counts_them_as_read():
    t = ArchiveTools(DOCS, "AAPL", AS_OF)
    hits = t.find("114.5")
    assert [h["document_id"] for h in hits] == ["sec:1:ex-99-1"]  # official only, not news
    assert "$114.5 billion" in hits[0]["sentence"] and "sec:1:ex-99-1" in t.read_ids
    from market_sentiment.llm import quote_in_text
    assert quote_in_text(hits[0]["sentence"], t.text("sec:1:ex-99-1"))
    assert t.find("quarterly revenue")[0]["document_id"] == "sec:1:ex-99-1"
    assert t.find("999.9") == []
    both = t.find("114.5 billion revenue and 12 percent")  # numbers inside words, two at once
    assert {h["match"] for h in both} == {114.5, 12.0}
    t.exclude_groups = {"sec:1"}  # the claim's own filing: its exhibits are left out
    assert t.find("114.5") == []


def test_parts_of_one_call_or_filing_are_one_source():
    from market_sentiment.agents.tools import source_group
    assert source_group("fool:AAPL:2026-11-02:prepared-4") == \
        source_group("fool:AAPL:2026-11-02:qa-1") == "fool:AAPL:2026-11-02"
    assert source_group("sec:0000320193-26-000024:ex-99-1") == "sec:0000320193-26-000024"
    assert source_group("n1") == "n1"


def test_a_verifier_that_does_not_finish_gives_unverified_not_not_found():
    class Loops(Scripted):
        def act(self, task, messages, tools):
            if task == "agent:verifier":
                assert tools[0]["toolSpec"]["name"] == "find"
                return {"id": f"v{len(messages)}", "name": "search", "input": {"query": "x"}}
            return super().act(task, messages, tools)

        def ask(self, task, prompt, schema, check=None):
            assert "never dispute it" in prompt
            return Review(verdict="accept", issues=[])

    out = workflow.build_workflow(Loops(), DOCS, TAXONOMY).invoke(
        {"symbol": "AAPL", "as_of": AS_OF,
         "stories": [{"story_id": "s1", "document_ids": ["n1", "sec:1:ex-99-1"]}]})
    [r] = out["results"]
    assert r["verification"] == "incomplete"
    assert {v["verdict"] for v in r["verdicts"]} == {"unverified"}
    registry = {}
    workflow.update_registry(registry, "AAPL", AS_OF, out["results"], "tax-1")
    f = workflow.features(registry, "AAPL", AS_OF, 168)
    assert f["claims_unverified"] == 1 and f["claims_not_found"] == 0
    t = tools()
    rejected = workflow.check_verdicts([Verdict(claim_index=0, verdict="unverified")], record(), t)
    assert "not yours to give" in rejected[0]
