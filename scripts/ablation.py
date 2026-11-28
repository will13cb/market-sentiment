"""Ablation against hand labels: specialists vs one combined call vs dictionary/FinBERT.

    python scripts/ablation.py --labels data/eval/labels.jsonl \\
        --documents data/archive/*/*/documents*.jsonl --methods specialists combined lm \\
        --lm-dictionary data/lm/Loughran-McDonald_MasterDictionary.csv

Refuses to run without hand-labelled lines. Prints JSON: per method, per field accuracy and
macro-F1 against the labels, plus LLM calls and cost per document. Cached answers are
reused, so the specialist method costs nothing for documents the pipeline already scored.
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_sentiment import ablation  # noqa: E402
from market_sentiment.models import Document  # noqa: E402


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Ablation against hand labels")
    parser.add_argument("--labels", type=Path, required=True)
    parser.add_argument("--documents", type=Path, nargs="+", required=True)
    parser.add_argument("--methods", nargs="+", default=["specialists", "combined"],
                        choices=["specialists", "combined", "lm", "finbert"])
    parser.add_argument("--lm-dictionary", type=Path, help="Loughran–McDonald Master Dictionary CSV")
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--store", type=Path, default=ROOT / "data/store.sqlite")
    parser.add_argument("--budget-usd", type=float, default=25.0)
    args = parser.parse_args(argv)

    labels = [json.loads(x) for x in args.labels.read_text().splitlines() if x.strip()]
    labels = [r for r in labels if any(v is not None for k, v in (r.get("labels") or {}).items()
                                       if k not in ("notes", "story_key"))]
    if not labels:
        parser.exit(2, "ablation: no hand-labelled lines yet (fill in labels; see eval/README.md)\n")
    docs = {}
    for path in args.documents:
        for line in path.read_text().splitlines():
            if line.strip():
                d = Document.model_validate_json(line)
                docs[d.document_id] = d
    rows = [r for r in labels if r["document_id"] in docs]
    results = {}
    if {"specialists", "combined"} & set(args.methods):
        from market_sentiment.llm import BedrockAgentModel, SampledModel
        from market_sentiment.store import Store
        from market_sentiment.trace import Tracer

        tracer = Tracer()
        bedrock = BedrockAgentModel(Store(args.store), budget_usd=args.budget_usd,
                                    temperature=0.0, tracer=tracer)
    for method in args.methods:
        predictions = {}
        if method == "specialists":
            sampled = SampledModel(bedrock, samples=args.samples)
            for r in rows:
                d = docs[r["document_id"]]
                predictions[f"{r['document_id']}|{r['symbol']}"] = {
                    f: sampled.extract(f, d, r["symbol"]).value.model_dump()
                    for f in ablation.FIELDS}
        elif method == "combined":
            for r in rows:
                predictions[f"{r['document_id']}|{r['symbol']}"] = ablation.combined(
                    bedrock, docs[r["document_id"]], r["symbol"], args.samples)
        elif method == "lm":
            if not args.lm_dictionary:
                parser.exit(2, "ablation: --lm-dictionary is required for the lm method\n")
            lists = ablation.load_lm(args.lm_dictionary)
            for r in rows:
                predictions[f"{r['document_id']}|{r['symbol']}"] = {
                    "event": {"direction": ablation.lm_direction(docs[r["document_id"]].text, lists)}}
        else:
            labels_out = ablation.finbert_direction([docs[r["document_id"]].text for r in rows])
            for r, label in zip(rows, labels_out):
                predictions[f"{r['document_id']}|{r['symbol']}"] = {"event": {"direction": label}}
        results[method] = {"fields": ablation.score(rows, predictions)}
        if method in ("specialists", "combined"):
            calls = [x for x in tracer.take() if x["kind"] == "llm"]
            results[method] |= {"llm_calls_per_document": round(len(calls) / len(rows), 2),
                                "usd_per_document": round(sum(x["usd"] for x in calls) / len(rows), 5)}
    print(json.dumps({"labelled_documents": len(rows), "methods": results}, indent=1))


if __name__ == "__main__":
    main()
