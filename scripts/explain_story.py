"""Follow one story through the workflow: what each agent said, what code did with it.

    python scripts/explain_story.py data/runs/poc-v3/20261106T210000Z --symbol AAPL
    python scripts/explain_story.py data/runs/poc-v3/20261106T210000Z --story story:AAPL:ce0d11df31

Reads only a run's output files (no LLM calls, no cost). For each story it prints, in the
order the workflow ran: how the documents were grouped (LLM, asked in both orders, then
code), each document's specialist labels with their quotes and sample agreement (LLM), the
tone code computed from them, how each document relates to the story's first one (LLM),
the story's tone (code), and how the story enters the stock's snapshot and its reading.
Every line is tagged [LLM] or [code]. Quotes come from the documents, so for the real
corpus keep the output out of the repository.
"""

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_sentiment import rules  # noqa: E402

FEATURES = ("event", "fact", "crowd", "relevance", "integrity", "management", "qa_pressure")


def jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()] \
        if path.exists() else []


def subgraph(m: dict) -> str:
    if m["source_type"] == "transcript":
        return "transcript_qa" if m.get("section") == "qa" else "transcript_prepared"
    if m["source_type"] == "news" and m.get("text_kind") == "summary":
        return "news_summary"
    return m["source_type"]


def labels(feature: str, value: dict, agreement: dict) -> str:
    parts = []
    for k, v in value.items():
        if k == "quote":
            continue
        share = agreement.get(f"{feature}.{k}")
        parts.append(f"{k}={v}" + ("" if share in (None, 1.0) else f" ({share:.0%} of samples)"))
    return ", ".join(parts)


def explain(folder: Path, story: dict, out=print) -> None:
    ms = {(m["document_id"], m["symbol"]): m for m in jsonl(folder / "measurements.jsonl")}
    relations = {r["other_id"]: r for r in jsonl(folder / "relations.jsonl")
                 if r["story_id"] == story["story_id"]}
    grouping = next((g for g in jsonl(folder / "groupings.jsonl")
                     if g["symbol"] == story["symbol"]
                     and set(story["document_ids"]) <= set(g["document_ids"])), None)
    snap = next((s for s in jsonl(folder / "snapshots.jsonl")
                 if s["symbol"] == story["symbol"]), None)
    docs = story["document_ids"]
    out(f"STORY {story['story_id']}: {story['symbol']}, {len(docs)} document(s), event "
        f"{story.get('event_type')}, first seen {story['first_available_at']}")
    out("")
    out("1. Grouping: which documents are one story")
    if grouping:
        out(f"   [LLM] the grouping agent saw {len(grouping['document_ids'])} documents about "
            f"{story['symbol']} and was asked twice, in both orders: "
            f"{'same answer' if grouping['stable'] else 'answers differed'} "
            f"({grouping['order_check']})")
        if grouping.get("hard_links"):
            out(f"   [code] linked before asking (shared event ID or identical text): "
                f"{grouping['hard_links']}")
        out("   [code] final: documents stay together only where both orders agreed"
            + ("; a document the agent left out was put back" if grouping.get("repaired")
               else ""))
    else:
        out("   [code] a single document: no grouping question needed")
    out("")
    out("2. Each document: the specialists' labels (LLM) and the tone code computes")
    for n, doc_id in enumerate(docs, 1):
        m = ms.get((doc_id, story["symbol"]))
        if not m:
            out(f"   {n}. {doc_id}: no measurement (quarantined?)")
            continue
        out(f"   {n}. {doc_id}  ({m['source']}, {m['source_type']}, {m.get('text_kind', 'full')}, "
            f"available {m['available_at']})")
        out(f"      [code] routed to the `{subgraph(m)}` subgraph; credibility "
            f"{m['credibility']}" + (f"; flags {m['flags']}" if m["flags"] else ""))
        shown = None
        for feature in FEATURES:
            value = m.get(feature)
            if value:
                out(f"      [LLM] {feature:12} {labels(feature, value, m.get('agreement', {}))}")
                quote = value.get("quote")
                if quote and quote != shown:  # one line per distinct quote
                    out(f"            quote: \"{quote[:160]}\"")
                    shown = quote
        counts = rules.scores_tone(SimpleNamespace(text_kind=m.get("text_kind", "full"),
                                                   flags=m["flags"]))
        out(f"      [code] tone {m['tone']:+.2f} from direction x magnitude"
            + ("" if counts else "; not counted toward tone (summary or flagged)"))
        if doc_id == story["anchor_id"]:
            out("      (the story's first document: the anchor)")
        elif doc_id in relations:
            r = relations[doc_id]
            if r.get("method") == "llm_both_orders":
                out(f"      [LLM] relation to {r['anchor_id']}: {r['relation']}, asked in "
                    f"both orders ({r['order_check']})")
            else:
                out(f"      [code] relation to {r['anchor_id']}: {r['relation']} "
                    "(identical text)")
    out("")
    out(f"3. [code] Story tone {story['tone_mean']:+.2f}: the mean tone of its counted documents"
        if story.get("tone_mean") is not None else "3. [code] Story tone: none (no counted documents)")
    out("")
    if snap:
        out(f"4. Into the {story['symbol']} snapshot at {snap['as_of']}")
        out(f"   [code] stock tone {snap['tone_mean']:+.2f} = mean over its {snap['story_count']} "
            f"stories, each story counted once (per document it would be "
            f"{snap['tone_mean_documents']:+.2f})" if snap.get("tone_mean") is not None
            else "   [code] stock tone: none")
        reading = snap.get("reading")
        if reading:
            driver = story["story_id"] in reading.get("key_driver_story_ids", [])
            out(f"   [LLM] reading: {reading['direction']} ({reading['confidence']} confidence); "
                f"this story is {'a key driver' if driver else 'not named as a key driver'}"
                f"; asked in both orders ({snap.get('reading_order_check')})")


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Follow one story through the workflow")
    parser.add_argument("folder", type=Path, help="One cutoff folder of a run")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--story", help="A story ID from stories.jsonl")
    group.add_argument("--symbol", help="Every story of this stock, largest first")
    args = parser.parse_args(argv)
    stories = jsonl(args.folder / "stories.jsonl")
    if args.story:
        picked = [s for s in stories if s["story_id"] == args.story]
    else:
        picked = sorted((s for s in stories if s["symbol"] == args.symbol.upper()),
                        key=lambda s: (-len(s["document_ids"]), s["story_id"]))
    if not picked:
        parser.exit(2, "explain_story: no such story in this folder\n")
    for n, story in enumerate(picked):
        if n:
            print("\n" + "-" * 78 + "\n")
        explain(args.folder, story)


if __name__ == "__main__":
    main()
