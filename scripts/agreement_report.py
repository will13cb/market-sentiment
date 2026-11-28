"""Compare pipeline outputs with hand labels. Prints a Markdown report.

    python scripts/agreement_report.py --labels eval/labels.jsonl --runs data/runs/*/ \\
        [--store data/store.sqlite] [--split held_out]

Reports, per label field: accuracy against hand labels (skipping null labels) and the most
common confusions; the agents' self-agreement across repeated samples; story grouping
agreement (pairs of documents put together or apart); the order-check breakdown; and
quarantine counts and total spend.
"""

import argparse
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

FIELDS = {
    "event_type": ("event", "event_type"), "direction": ("event", "direction"),
    "magnitude": ("event", "magnitude"), "orientation": ("event", "orientation"),
    "claim_status": ("fact", "claim_status"), "hedging": ("fact", "hedging"),
    "emotion": ("crowd", "emotion"), "intensity": ("crowd", "intensity"),
    "sarcasm": ("crowd", "sarcasm"), "relevance": ("relevance", "relevance"),
    "stance": ("relevance", "stance"), "manipulation": ("integrity", "manipulation"),
}


def _jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def load_runs(run_dirs: list[Path]) -> dict:
    data = {"measurements": {}, "groupings": [], "relations": [], "snapshots": [],
            "quarantine": []}
    for run in run_dirs:
        for m in _jsonl(run / "measurements.jsonl"):
            data["measurements"][(m["document_id"], m["symbol"])] = m  # later runs win
        for name in ("groupings", "relations", "snapshots", "quarantine"):
            data[name].extend(_jsonl(run / f"{name}.jsonl"))
    return data


def report(labels: list[dict], data: dict, spend: float | None) -> str:
    lines = ["# Agreement report", ""]
    measured = data["measurements"]
    joined = [(row, measured.get((row["document_id"], row["symbol"]))) for row in labels]
    missing = sum(m is None for _, m in joined)
    lines.append(f"Labelled lines: {len(labels)}; with a measurement: {len(labels) - missing}; "
                 f"not measured (outside the run window, mention-only or quarantined): {missing}")
    lines += ["", "## Labels vs hand labels", "",
              "| Field | Compared | Accuracy | Mean self-agreement | Top confusions (hand → agent) |",
              "| --- | --- | --- | --- | --- |"]
    for field, (group, key) in FIELDS.items():
        pairs = [
            (row["labels"].get(field), (m.get(group) or {}).get(key))
            for row, m in joined
            if m is not None and row["labels"].get(field) is not None and m.get(group)
        ]
        agreement = [
            m["agreement"][f"{group}.{key}"] for _, m in joined
            if m is not None and f"{group}.{key}" in m.get("agreement", {})
        ]
        if not pairs:
            lines.append(f"| `{field}` | 0 | – | – | – |")
            continue
        correct = sum(h == a for h, a in pairs)
        confusions = Counter((h, a) for h, a in pairs if h != a).most_common(3)
        lines.append(
            f"| `{field}` | {len(pairs)} | {correct / len(pairs):.0%} | "
            + (f"{sum(agreement) / len(agreement):.2f}" if agreement else "–") + " | "
            + (", ".join(f"{h} → {a} ({n})" for (h, a), n in confusions) or "none") + " |"
        )

    # Story grouping: for each labelled pair of documents of one stock, together or apart?
    final = {}
    for g in data["groupings"]:
        for i, group in enumerate(g["final"]):
            for doc_id in group:
                final[(g["symbol"], doc_id)] = (g["symbol"], tuple(g["document_ids"]), i)
    by_symbol = defaultdict(list)
    for row in labels:
        if row["labels"].get("story_key") and (row["symbol"], row["document_id"]) in final:
            by_symbol[row["symbol"]].append(row)
    agree = total = 0
    for rows in by_symbol.values():
        for a, b in combinations(rows, 2):
            hand = a["labels"]["story_key"] == b["labels"]["story_key"]
            agent = final[(a["symbol"], a["document_id"])] == final[(b["symbol"], b["document_id"])]
            agree += hand == agent
            total += 1
    lines += ["", "## Story grouping", "",
              f"Document pairs compared: {total}; same together/apart decision: "
              + (f"{agree / total:.0%}" if total else "–")]

    checks = Counter(x.get("order_check") for x in data["groupings"] + data["relations"]
                     if x.get("order_check"))
    checks.update(s.get("reading_order_check") for s in data["snapshots"]
                  if s.get("reading_order_check"))
    lines += ["", "## Order checks (groupings, relations, readings)", "",
              ", ".join(f"{k}: {v}" for k, v in sorted(checks.items())) or "none"]
    stages = Counter(q["stage"] for q in data["quarantine"])
    lines += ["", "## Quarantine", "",
              ", ".join(f"{k}: {v}" for k, v in sorted(stages.items())) or "none"]
    if spend is not None:
        lines += ["", "## Spend", "", f"Total recorded Bedrock spend in the store: ${spend:.4f}"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--labels", type=Path, required=True)
    parser.add_argument("--runs", type=Path, nargs="+", required=True)
    parser.add_argument("--store", type=Path)
    parser.add_argument("--split", choices=["tune", "held_out"])
    args = parser.parse_args(argv)
    labels = [row for row in _jsonl(args.labels) if not args.split or row["split"] == args.split]
    spend = None
    if args.store and args.store.exists():
        with sqlite3.connect(args.store) as db:
            (spend,) = db.execute("SELECT COALESCE(SUM(usd), 0) FROM spend").fetchone()
    sys.stdout.write(report(labels, load_runs(args.runs), spend))


if __name__ == "__main__":
    main()
