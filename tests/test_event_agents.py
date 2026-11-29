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
    """Analyst reads then finishes; verifier reads the filing then finishes; the critic asks
    for one revision, then accepts."""

    def __init__(self):
        self.critic_calls = 0
        self.analyst_finishes = 0

    def ask(self, task, prompt, schema, check=None):
        if task == "agent:critic":
            self.critic_calls += 1
            if self.critic_calls == 1:
                return Review(verdict="revise", issues=[{"target": "summary", "problem":
                                                          "missing_key_fact"}])
            return Review(verdict="accept", issues=[])
        steps = json.loads(prompt.split("TRANSCRIPT so far (your actions and the tool results):\n")[1])
        if task == "agent:analyst":
            if not steps:
                action = {"tool": "read", "document_id": "n1"}
            else:
                self.analyst_finishes += 1
                assert ("REVISION" in prompt) == (self.analyst_finishes == 2)
                action = {"tool": "finish", "output": record().model_dump()}
        else:
            action = ({"tool": "read", "document_id": "sec:1:ex-99-1"} if not steps else
                      {"tool": "finish", "output": [{"claim_index": 0, "verdict": "supported",
                       "document_id": "sec:1:ex-99-1",
                       "quote": "The Company posted quarterly revenue of $114.5 billion"}]})
        parsed = schema.model_validate({"action": action})
        if check:
            check(parsed)
        return parsed


def test_critic_sends_the_record_back_once_then_accepts():
    model = Scripted()
    graph = workflow.build_workflow(model, DOCS, TAXONOMY)
    out = graph.invoke({"symbol": "AAPL", "as_of": AS_OF,
                        "stories": [{"story_id": "s1", "document_ids": ["n1", "sec:1:ex-99-1"]}]})
    [r] = out["results"]
    assert r["accepted"] and r["revisions"] == 1 and model.analyst_finishes == 2
    assert r["verdicts"][0]["verdict"] == "supported"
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
