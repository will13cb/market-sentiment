"""`market-sentiment-events`: run the event-intelligence agents over a scoring run.

    market-sentiment-events run --run-dir data/runs/poc-v2 \\
        --input data/archive/*/*/documents*.jsonl --symbols AAPL XOM
    market-sentiment-events approve --run-dir data/runs/poc-v2 --proposal <id>

`run` processes cutoffs oldest first. For each stock it sends every story whose documents
are new since the event registry last saw them through the analyst, verifier and critic,
updates the registry, and writes event features. At the end the taxonomy steward proposes
classes for unclassified events; nothing changes until `approve`.

Outputs in <run-dir>/events/: registry.jsonl (one line per event version), features.jsonl
(one line per stock and cutoff), runs.jsonl (every story result, including failures),
taxonomy_proposals.jsonl, and trace.jsonl.
"""

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from ..models import Document, latest_documents
from ..trace import Tracer
from . import workflow


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()] \
        if path.exists() else []


def run(args) -> dict:
    taxonomy = workflow.load_taxonomy(args.taxonomy)
    documents = latest_documents([Document.model_validate_json(x) for p in args.input
                                  for x in p.read_text().splitlines() if x.strip()])
    tracer = Tracer()
    if args.stub:
        from .stub import StubEventModel
        model = StubEventModel()
    else:
        from ..llm import BedrockAgentModel
        from ..store import Store
        model = BedrockAgentModel(Store(args.store), budget_usd=args.budget_usd,
                                  temperature=0.0, tracer=tracer)
    graph = workflow.build_workflow(model, documents, taxonomy, args.window_hours)
    out = args.run_dir / "events"
    out.mkdir(parents=True, exist_ok=True)
    registry: dict = {}
    seen_docs: dict[str, set] = {}
    lines = {"registry": [], "features": [], "runs": []}
    symbols = {s.upper() for s in args.symbols}
    for folder in sorted(p for p in args.run_dir.iterdir()
                         if p.is_dir() and p.name[:1].isdigit()):
        as_of = datetime.strptime(folder.name, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        stories = [s for s in _jsonl(folder / "stories.jsonl") if s["symbol"] in symbols]
        for symbol in sorted(symbols):
            todo = []
            for s in stories:
                if s["symbol"] != symbol:
                    continue
                docs = set(s["document_ids"])
                known = seen_docs.get(symbol, set())
                if docs - known:  # only stories with documents the registry hasn't seen
                    todo.append({"story_id": s["story_id"], "document_ids": s["document_ids"]})
            if todo:
                result = graph.invoke({"symbol": symbol, "as_of": as_of, "stories": todo})
                for r in result.get("results", []):
                    lines["runs"].append(r | {"symbol": symbol, "as_of": as_of.isoformat()})
                    seen_docs.setdefault(symbol, set()).update(r["document_ids"])
                lines["registry"] += workflow.update_registry(
                    registry, symbol, as_of, result.get("results", []), taxonomy["version"])
            lines["features"].append(workflow.features(registry, symbol, as_of,
                                                       args.window_hours))
        print(f"{folder.name}: {len(lines['runs'])} story runs, {len(registry)} events",
              file=sys.stderr)
    proposals = workflow.steward(model, registry, taxonomy)
    for name, rows in lines.items():
        (out / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (out / "taxonomy_proposals.jsonl").write_text(
        "".join(json.dumps(p) + "\n" for p in proposals))
    Tracer.write(out / "trace.jsonl", tracer.take())
    summary = {"events": len(registry), "story_runs": len(lines["runs"]),
               "accepted": sum(r["accepted"] for r in lines["runs"]),
               "failed": sum(r["record"] is None for r in lines["runs"]),
               "proposals": len(proposals)}
    print(json.dumps(summary))
    return summary


def approve_cmd(args) -> None:
    path = args.run_dir / "events" / "taxonomy_proposals.jsonl"
    proposals = _jsonl(path)
    match = next((p for p in proposals if p["id"] == args.proposal and p["status"] == "pending"),
                 None)
    if match is None:
        raise SystemExit(f"market-sentiment-events: no pending proposal {args.proposal}")
    taxonomy = workflow.approve(match, args.taxonomy)
    match["status"] = f"approved into {taxonomy['version']}"
    path.write_text("".join(json.dumps(p) + "\n" for p in proposals))
    print(json.dumps({"approved": match["id"], "taxonomy_version": taxonomy["version"]}))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Event-intelligence agents")
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="Analyse, verify and critique events over a scoring run")
    r.add_argument("--run-dir", type=Path, required=True, help="A scoring run's --out-dir")
    r.add_argument("--input", type=Path, nargs="+", required=True, help="Document JSONL file(s)")
    r.add_argument("--symbols", nargs="+", required=True)
    r.add_argument("--window-hours", type=int, default=168)
    r.add_argument("--taxonomy", type=Path, default=workflow.TAXONOMY)
    r.add_argument("--store", type=Path, default=Path("data/store.sqlite"))
    r.add_argument("--budget-usd", type=float, default=25.0)
    r.add_argument("--stub", action="store_true", help="Offline stub agents (no Bedrock)")
    a = sub.add_parser("approve", help="Approve a taxonomy proposal (a person's decision)")
    a.add_argument("--run-dir", type=Path, required=True)
    a.add_argument("--proposal", required=True)
    a.add_argument("--taxonomy", type=Path, default=workflow.TAXONOMY)
    args = parser.parse_args(argv)
    run(args) if args.command == "run" else approve_cmd(args)


if __name__ == "__main__":
    main()
