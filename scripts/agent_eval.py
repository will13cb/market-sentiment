"""Evaluate the event agents without hand labels, by planting errors in accepted records.

    python scripts/agent_eval.py --run-dir data/runs/poc-v2 \\
        --input data/archive/*/*/documents*.jsonl --claims 20 --records 20

- Verifier: each sampled claim the verifier had marked "supported" gets its value changed
  by +15%; the verifier runs again on the altered claim. Detection = it no longer says
  "supported".
- Critic: each sampled accepted record gets one invented summary sentence that cites a
  real quote but says something the quote doesn't. Detection = the critic asks for a
  revision (any issue).
- Code checks: fabricated quotes and uncited documents are rejected by construction (see
  tests/test_event_agents.py); counted here from the run's own rejections.
- Consistency: in the registry, how often an event's class changes between versions.

Writes <run-dir>/events/eval.json. Altered records live only in memory.
"""

import argparse
import json
import random
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_sentiment.agents import loop, workflow  # noqa: E402
from market_sentiment.agents.schemas import EventRecord, Sentence, Verdict, VerifierOutput  # noqa: E402
from market_sentiment.agents.tools import ArchiveTools  # noqa: E402
from market_sentiment.models import Document, latest_documents  # noqa: E402

PLANTED = "The company also announced a ${:,} million share buyback the same day."


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def altered_claim(record: EventRecord, index: int, factor: float = 1.15) -> EventRecord:
    claims = [c.model_copy(update={"value": round(c.value * factor, 4)}) if n == index else c
              for n, c in enumerate(record.claims)]
    return record.model_copy(update={"claims": claims})


def planted_sentence(record: EventRecord, seed: int) -> EventRecord:
    """An invented sentence citing a real quote that doesn't support it."""
    real = record.summary[0]
    fake = Sentence(text=PLANTED.format(1000 + seed * 250), document_id=real.document_id,
                    quote=real.quote)
    return record.model_copy(update={"summary": [*record.summary[:3], fake]})


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Planted-error evaluation of the event agents")
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--input", type=Path, nargs="+", required=True)
    parser.add_argument("--claims", type=int, required=True, help="Supported claims to alter")
    parser.add_argument("--records", type=int, required=True, help="Accepted records to plant in")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--store", type=Path, default=ROOT / "data/store.sqlite")
    parser.add_argument("--budget-usd", type=float, default=25.0)
    args = parser.parse_args(argv)

    from market_sentiment.llm import BedrockAgentModel
    from market_sentiment.store import Store
    from market_sentiment.trace import Tracer

    documents = latest_documents([Document.model_validate_json(x) for p in args.input
                                  for x in p.read_text().splitlines() if x.strip()])
    runs = [r for r in _jsonl(args.run_dir / "events" / "runs.jsonl") if r.get("accepted")]
    rng = random.Random(args.seed)
    tracer = Tracer()
    model = BedrockAgentModel(Store(args.store), budget_usd=args.budget_usd, temperature=0.0,
                              tracer=tracer)

    # Verifier: altered values.
    supported = [(r, v["claim_index"]) for r in runs for v in r["verdicts"]
                 if v["verdict"] == "supported"]
    rng.shuffle(supported)
    verifier_rows = []
    for r, index in supported[:args.claims]:
        record = altered_claim(EventRecord.model_validate(r["record"]), index)
        only = record.model_copy(update={"claims": [record.claims[index]]})
        tools = ArchiveTools(documents, r["symbol"], datetime.fromisoformat(r["as_of"]), 168,
                             official_any_age=True)
        official = tools.official_listing()
        try:
            out, _ = loop.run(model, "verifier", workflow.verifier_brief(r["symbol"], only, official),
                              VerifierOutput, tools,
                              check=lambda o, rec=only, t=tools: workflow._raise_if(
                                  workflow.check_verdicts(o.verdicts, rec, t)),
                              finish_description="Submit one verdict per claim.", find=True)
            verdict = out.verdicts[0].verdict
        except ValueError:
            verdict = "failed"
        verifier_rows.append({"story_id": r["story_id"], "metric": only.claims[0].metric,
                              "verdict_on_altered": verdict})

    # Critic: planted unsupported sentence.
    rng.shuffle(runs)
    critic_rows = []
    for n, r in enumerate(runs[:args.records]):
        record = planted_sentence(EventRecord.model_validate(r["record"]), n)
        tools = ArchiveTools(documents, r["symbol"], datetime.fromisoformat(r["as_of"]), 168,
                             official_any_age=True)
        cited = sorted({s.document_id for s in record.summary} | {c.document_id for c in record.claims})
        evidence = {i: tools.text(i)[:3000] for i in cited if tools.text(i)}
        verdicts = [Verdict.model_validate(v) for v in r["verdicts"]]
        try:
            review = model.ask("agent:critic", workflow.critic_prompt(r["symbol"], record, verdicts,
                                                                      evidence),
                               workflow.Review)
            caught = review.verdict == "revise"
            pointed = any(i.target == "summary" and i.index == len(record.summary) - 1
                          for i in review.issues)
        except ValueError:
            caught, pointed = None, None
        critic_rows.append({"story_id": r["story_id"], "revise": caught,
                            "points_at_planted_sentence": pointed})

    registry = _jsonl(args.run_dir / "events" / "registry.jsonl")
    later = [e for e in registry if e["version"] > 1]
    all_runs = _jsonl(args.run_dir / "events" / "runs.jsonl")
    def share(rows, key, value=True):
        valid = [x for x in rows if x[key] is not None]
        return None if not valid else round(sum(x[key] == value for x in valid) / len(valid), 3)

    result = {
        "verifier": {"altered_claims": len(verifier_rows),
                     "detected_share": None if not verifier_rows else round(
                         sum(x["verdict_on_altered"] not in ("supported", "failed")
                             for x in verifier_rows) / len(verifier_rows), 3),
                     "still_supported": sum(x["verdict_on_altered"] == "supported"
                                            for x in verifier_rows),
                     "rows": verifier_rows},
        "critic": {"planted_records": len(critic_rows),
                   "detected_share": share(critic_rows, "revise"),
                   "points_at_planted_share": share(critic_rows, "points_at_planted_sentence"),
                   "rows": critic_rows},
        "run": {"story_runs": len(all_runs), "accepted": sum(r["accepted"] for r in all_runs),
                "failed": sum(r["record"] is None for r in all_runs),
                "revised_at_least_once": sum(r["revisions"] > 0 for r in all_runs)},
        "consistency": {"event_versions_after_first": len(later),
                        "class_changed": sum(e["class_changed"] for e in later)},
        "usd": round(sum(x.get("usd") or 0 for x in tracer.records if x["kind"] == "llm"), 4),
    }
    (args.run_dir / "events" / "eval.json").write_text(json.dumps(result, indent=1))
    print(json.dumps({k: v for k, v in result.items()} | {
        "verifier": {k: v for k, v in result["verifier"].items() if k != "rows"},
        "critic": {k: v for k, v in result["critic"].items() if k != "rows"}}, indent=1))


if __name__ == "__main__":
    main()
