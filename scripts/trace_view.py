"""Summarise a run's local trace (trace.jsonl, one per cutoff folder).

    python scripts/trace_view.py data/runs/poc/20261106T210000Z
    python scripts/trace_view.py data/runs/poc --gantt AAPL   # one folder: a mermaid Gantt

Shows LLM calls, cache hits, tokens, cost and time per stage and feature, invalid answers
and retries, node time, and the slowest calls. Reads only trace files (no prompt or reply
text is ever stored in them).
"""

import argparse
import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path


def load(path: Path) -> list[dict]:
    files = [path / "trace.jsonl"] if (path / "trace.jsonl").exists() else sorted(
        path.glob("*/trace.jsonl"))
    return [json.loads(line) for f in files for line in f.read_text().splitlines() if line]


def summary(records: list[dict]) -> dict:
    llm = [r for r in records if r["kind"] == "llm"]
    by_stage: dict[str, dict] = defaultdict(lambda: defaultdict(float))
    for r in llm:
        key = f"{r.get('stage', '?')}:{r['feature']}" if r.get("feature") else r.get("stage", "?")
        row = by_stage[key]
        row["calls"] += 1
        row["cache_hits"] += bool(r.get("cache_hit"))
        row["tokens_in"] += r.get("tokens_in") or 0
        row["tokens_out"] += r.get("tokens_out") or 0
        row["usd"] += r.get("usd") or 0
        row["ms"] += r.get("duration_ms") or 0
    nodes: dict[str, dict] = defaultdict(lambda: defaultdict(float))
    for r in records:
        if r["kind"] == "node":
            name = f"{r['subgraph']}:{r['node']}" if r.get("subgraph") else r["node"]
            nodes[name]["runs"] += 1
            nodes[name]["ms"] += r["duration_ms"]
    fresh = [r for r in llm if not r.get("cache_hit")]
    return {
        "llm_calls": len(llm),
        "cache_hits": sum(bool(r.get("cache_hit")) for r in llm),
        "usd": round(sum(r.get("usd") or 0 for r in llm), 4),
        "invalid_answers": sum(r["kind"] == "invalid" for r in records),
        "retries": sum((r.get("attempt") or 0) > 0 for r in llm),
        "cut_off_replies": sum(r.get("stop_reason") == "max_tokens" for r in llm),
        "by_stage": {k: {f: round(v, 4) for f, v in row.items()}
                     for k, row in sorted(by_stage.items())},
        "nodes": {k: {"runs": int(v["runs"]), "ms": round(v["ms"], 1)}
                  for k, v in sorted(nodes.items(), key=lambda kv: -kv[1]["ms"])},
        "slowest_calls": [
            {k: r.get(k) for k in ("stage", "feature", "symbol", "document_id", "order",
                                   "sample", "attempt", "duration_ms", "tokens_out")}
            for r in sorted(fresh, key=lambda r: -(r.get("duration_ms") or 0))[:5]
        ],
    }


def gantt(records: list[dict], symbol: str) -> str:
    """Mermaid Gantt of one stock's fresh LLM calls (cache hits take no time)."""
    lines = ["gantt", f"  title LLM calls for {symbol}", "  dateFormat x", "  axisFormat %M:%S"]
    by_stage: dict[str, list[dict]] = defaultdict(list)
    for r in records:
        if r["kind"] == "llm" and r.get("symbol") == symbol and not r.get("cache_hit"):
            by_stage[r.get("stage", "?")].append(r)
    for stage, rows in by_stage.items():
        lines.append(f"  section {stage}")
        for n, r in enumerate(sorted(rows, key=lambda r: r["at"])):
            end = datetime.fromisoformat(r["at"])
            start = end - timedelta(milliseconds=r.get("duration_ms") or 0)
            label = (r.get("feature") or r.get("order") or stage).replace(":", " ")
            lines.append(f"  {label} {n} :{int(start.timestamp() * 1000)}, "
                         f"{int(end.timestamp() * 1000)}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Summarise trace.jsonl files")
    parser.add_argument("path", type=Path, help="A cutoff folder or a whole run directory")
    parser.add_argument("--gantt", metavar="SYMBOL", help="Print a mermaid Gantt for a stock")
    args = parser.parse_args(argv)
    records = load(args.path)
    print(gantt(records, args.gantt) if args.gantt else json.dumps(summary(records), indent=1))


if __name__ == "__main__":
    main()
