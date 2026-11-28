"""Run or report the context-sensitivity experiment (src/market_sentiment/context_experiment.py).

    python scripts/context_experiment.py run --limit 165        # Bedrock; cached answers are free
    python scripts/context_experiment.py report                 # metrics from the saved labels

Inputs: full-text news documents (`data/archive/s3/news/documents.jsonl`) and the vendor's
headline + summary from the news raw records in the private bucket. Output goes to
`data/experiments/context/` (git-ignored: derived from licensed text): `labels.jsonl` with
one row per (article, condition), and `metrics.json`. A run over articles already measured
reuses the cached answers and adds only the `full_rerun` noise-floor calls.
"""

import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_sentiment import context_experiment as ce  # noqa: E402
from market_sentiment.models import Document  # noqa: E402

OUT = ROOT / "data" / "experiments" / "context"


def load_articles(documents: Path, bucket: str | None, raw: Path | None, limit: int | None):
    docs = [Document.model_validate_json(line) for line in documents.read_text().splitlines()
            if line.strip()]
    if raw:
        raw_rows = [json.loads(x) for x in raw.read_text().splitlines() if x.strip()]
    else:
        from market_sentiment.collect.storage import S3Archive

        raw_rows = [json.loads(x) for x in S3Archive(bucket).read_lines("raw").get("news", [])]
    summaries = {r["source_id"]: (r.get("finnhub") or {}).get("summary", "") for r in raw_rows}
    full = [d for d in docs if d.text_kind == "full" and summaries.get(d.document_id)]
    full.sort(key=lambda d: d.document_id)
    return [(d, summaries[d.document_id]) for d in full[:limit]]


def run(args) -> None:
    from market_sentiment.llm import BedrockAgentModel, SampledModel
    from market_sentiment.store import Store

    store = Store(args.store)
    base = BedrockAgentModel(store, budget_usd=args.budget_usd, temperature=0.0)
    model = SampledModel(base, samples=args.samples)
    # The noise floor: the same full text through new sample numbers (new calls, not the
    # cached answers of the `full` condition), at the same model and temperature.
    rerun = SampledModel(ce.OffsetSamples(base, args.samples), samples=args.samples)
    articles = load_articles(args.documents, args.bucket, args.raw, args.limit)
    OUT.mkdir(parents=True, exist_ok=True)
    spent = store.spent_usd()

    def measure(item):
        document, summary = item
        symbol = document.symbols[0]
        rows = []
        inputs = ce.variants(document, summary)
        inputs["full_rerun"] = inputs["full"]
        for condition, variant in inputs.items():
            asker = rerun if condition == "full_rerun" else model
            labels, agreement = {}, {}
            for feature in ce.FEATURES:
                try:
                    out = asker.extract(feature, variant, symbol)
                except ValueError as exc:  # no valid answer: recorded, not guessed
                    labels[feature] = None
                    agreement[f"{feature}.error"] = str(exc)[:80]
                    continue
                labels[feature] = out.value.model_dump(exclude={"quote"})
                agreement |= out.agreement
            rows.append({"article": document.document_id, "condition": condition,
                         "symbol": symbol, "publisher": document.source,
                         "length": ce.length_bucket(len(document.text)),
                         "chars": len(variant.text),
                         "labels": {k: v for k, v in labels.items() if v is not None},
                         "agreement": {k: v for k, v in agreement.items()
                                       if isinstance(v, float)}})
        return rows

    with ThreadPoolExecutor(args.max_concurrency) as pool:
        results = [row for rows in pool.map(measure, articles) for row in rows]
    (OUT / "labels.jsonl").write_text("".join(json.dumps(r) + "\n" for r in results))
    print(f"{len(articles)} articles, {len(results)} rows; spend this run "
          f"${store.spent_usd() - spent:.4f}", file=sys.stderr)
    report(args)


def report(args) -> None:
    rows = [json.loads(x) for x in (OUT / "labels.jsonl").read_text().splitlines() if x]
    metrics = ce.compare(rows) | {
        "by_publisher": ce.breakdown(rows, "publisher"),
        "by_length": ce.breakdown(rows, "length"),
        "mean_chars": {c: round(sum(r["chars"] for r in rows if r["condition"] == c)
                                / max(1, sum(r["condition"] == c for r in rows)))
                       for c in ce.CONDITIONS},
    }
    (OUT / "metrics.json").write_text(json.dumps(metrics, indent=1))
    print(json.dumps(metrics, indent=1))


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Context-sensitivity experiment")
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run")
    r.add_argument("--documents", type=Path,
                   default=ROOT / "data/archive/s3/news/documents.jsonl")
    r.add_argument("--bucket", default=os.environ.get("ARCHIVE_BUCKET", "amzn-s3-ns-bucket7"))
    r.add_argument("--raw", type=Path, help="Local news raw JSONL instead of the bucket")
    r.add_argument("--limit", type=int)
    r.add_argument("--samples", type=int, default=3)
    r.add_argument("--max-concurrency", type=int, default=16)
    r.add_argument("--budget-usd", type=float, default=25.0)
    r.add_argument("--store", type=Path, default=ROOT / "data/store.sqlite")
    sub.add_parser("report")
    args = parser.parse_args(argv)
    run(args) if args.command == "run" else report(args)


if __name__ == "__main__":
    main()
