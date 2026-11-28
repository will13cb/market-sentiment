"""Summarise a scoring run directory (one subfolder per cutoff) for docs/poc-report.md.

    python scripts/poc_summary.py data/runs/poc

Prints JSON: unique measurements by source, relevance mix of news, quarantines by stage
and feature, label agreement and the least stable fields, order checks, relations, and
the Fed snapshot per meeting. Reads only the run's output files; no network, no LLM.
"""

import json
import sys
from collections import Counter
from pathlib import Path


def lines(path: Path):
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()] if path.exists() else []


def summarise(run_dir: Path) -> dict:
    folders = sorted(p for p in run_dir.iterdir() if p.is_dir())
    meas, macro, quarantined = {}, {}, {}
    groupings, relations, snapshots, macro_snaps = [], [], [], []
    for f in folders:
        meas |= {(m["document_id"], m["symbol"]): m for m in lines(f / "measurements.jsonl")}
        macro |= {m["document_id"]: m for m in lines(f / "macro_measurements.jsonl")}
        quarantined |= {(q["stage"], tuple(q["document_ids"]), q.get("feature")): q
                        for q in lines(f / "quarantine.jsonl")}
        groupings += lines(f / "groupings.jsonl")
        relations += lines(f / "relations.jsonl")
        snapshots += lines(f / "snapshots.jsonl")
        macro_snaps += lines(f / "macro_snapshots.jsonl")
    agreement = [v for m in [*meas.values(), *macro.values()] for v in m["agreement"].values()]
    per_field, split = Counter(), Counter()
    for m in [*meas.values(), *macro.values()]:
        for k, v in m["agreement"].items():
            per_field[k] += 1
            split[k] += v < 1
    news = [m for m in meas.values() if m["source_type"] == "news"]
    by_meeting = {}
    for s in macro_snaps:
        if "statement" in s["stance_balance_by_kind"]:
            by_meeting.setdefault(tuple(s["meetings"])[-1], s)  # first snapshot after it
    return {
        "cutoffs": len(folders),
        "measurements": len(meas),
        "fed_measurements": len(macro),
        "by_source": dict(Counter(m["source_type"] + (f"/{m['section']}" if m.get("section")
                                                      else "") for m in meas.values())),
        "news_relevance": dict(Counter(m["relevance"]["relevance"] for m in news)),
        "news_text_kind": dict(Counter(m["text_kind"] for m in news)),
        "news_flags": dict(Counter(f for m in news for f in m["flags"])),
        "quarantined": len(quarantined),
        "quarantined_by_stage": dict(Counter(k[0] for k in quarantined)),
        "quarantine_quote_not_found": sum("quote not found" in q["error"]
                                          for q in quarantined.values()),
        "labels": len(agreement),
        "unanimous_share": round(sum(a == 1 for a in agreement) / len(agreement), 3),
        "least_stable_fields": sorted(((round(split[k] / per_field[k], 3), k)
                                       for k in per_field), reverse=True)[:6],
        "grouping_order_checks": dict(Counter(str(g.get("order_check")) for g in groupings)),
        "grouping_failed": sum(g["method"] == "failed" for g in groupings),
        "relation_order_checks": dict(Counter(str(r.get("order_check")) for r in relations)),
        "relations": dict(Counter(r["relation"] for r in relations)),
        "reading_order_checks": dict(Counter(str(s.get("reading_order_check"))
                                             for s in snapshots if s["story_count"])),
        "fed_by_meeting": {
            meeting: {"as_of": s["as_of"], "documents": s["document_count"],
                      "statement": s["stance_balance_by_kind"].get("statement"),
                      "presconf": s["stance_balance_by_kind"].get("presconf"),
                      "gap": s["statement_presser_gap"], "guidance": s["guidance_counts"]}
            for meeting, s in sorted(by_meeting.items())
        },
    }


if __name__ == "__main__":
    print(json.dumps(summarise(Path(sys.argv[1] if len(sys.argv) > 1 else "data/runs/poc")),
                     indent=1))
