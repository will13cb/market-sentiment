"""Draw a stratified, deterministic sample of (document, stock) pairs to hand-label.

    python scripts/sample_eval_set.py --documents archive/documents/*.jsonl \\
        examples/documents.jsonl --max 150 --output eval/labels.template.jsonl

Strata are (stock, source type); each stratum contributes in turn until --max is reached.
Order inside a stratum is a hash of the document ID and --seed, so the same inputs and
seed always give the same sample. About 30% of lines are marked held out.
"""

import argparse
import hashlib
import json
import sys
from itertools import zip_longest
from pathlib import Path

LABEL_FIELDS = [
    "event_type", "direction", "magnitude", "orientation", "claim_status", "hedging",
    "emotion", "intensity", "sarcasm", "relevance", "stance", "manipulation", "story_key",
]


def _rank(seed: str, *parts: str) -> str:
    return hashlib.sha256("|".join((seed, *parts)).encode()).hexdigest()


def sample(documents: list[dict], limit: int, seed: str, held_out: float = 0.3) -> list[dict]:
    strata: dict[tuple[str, str], list[tuple[dict, str]]] = {}
    seen = set()
    for doc in documents:
        for symbol in sorted({s.upper() for s in doc["symbols"]}):
            if (doc["document_id"], symbol) in seen:
                continue
            seen.add((doc["document_id"], symbol))
            strata.setdefault((symbol, doc["source_type"]), []).append((doc, symbol))
    ordered = [
        sorted(items, key=lambda item: _rank(seed, item[0]["document_id"], item[1]))
        for _, items in sorted(strata.items())
    ]
    picked = [pair for row in zip_longest(*ordered) for pair in row if pair][:limit]
    out = []
    for doc, symbol in picked:
        split = "held_out" if int(_rank(seed, "split", doc["document_id"], symbol)[:8], 16) < (
            held_out * 16**8) else "tune"
        out.append({
            "document_id": doc["document_id"], "symbol": symbol,
            "source_type": doc["source_type"], "source": doc["source"],
            "published_at": doc["published_at"], "text": doc["text"], "split": split,
            "labels": {field: None for field in LABEL_FIELDS}, "notes": "",
        })
    return out


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--documents", type=Path, nargs="+", required=True)
    parser.add_argument("--max", type=int, default=150)
    parser.add_argument("--seed", default="eval-v1")
    parser.add_argument("--output", type=Path, default=Path("eval/labels.template.jsonl"))
    args = parser.parse_args(argv)
    documents = [
        json.loads(line)
        for path in args.documents
        for line in path.read_text().splitlines()
        if line.strip()
    ]
    rows = sample(documents, args.max, args.seed)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    held = sum(r["split"] == "held_out" for r in rows)
    print(f"{len(rows)} lines ({held} held out) -> {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
