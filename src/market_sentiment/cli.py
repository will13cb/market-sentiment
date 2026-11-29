"""Command line: run the multi-agent graph for one or more snapshot times."""

import argparse
import json
from datetime import datetime
from pathlib import Path

from .graph import build_graph
from .llm import DEFAULT_MODEL, BedrockAgentModel, BudgetExceeded, SampledModel, StubAgentModel
from .models import latest_documents
from .prompts import PROMPT_VERSION
from .rules import RULES_VERSION
from .store import Store
from .trace import TraceCallback, Tracer


def _parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"timestamp needs a timezone: {value}")
    return parsed


def _read_jsonl(paths: list[Path] | None) -> list[dict]:
    """Records from one or more JSONL files, in the order given."""
    return [
        json.loads(line)
        for path in paths or []
        for line in path.read_text().splitlines()
        if line.strip()
    ]


def _write_jsonl(path: Path, items) -> None:
    with path.open("w") as handle:
        for item in items:
            handle.write(item.model_dump_json() + "\n")


def graph_model_name(model, samples: int) -> str:
    """The name snapshots are stored under, so history compares like with like."""
    return SampledModel(model, samples).name


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Measure stock sentiment with LangGraph agents")
    parser.add_argument("--input", type=Path, nargs="+", required=True,
                        help="Document JSONL file(s), e.g. archive/documents/*.jsonl")
    parser.add_argument("--events", type=Path, nargs="+",
                        help="Known-event JSONL file(s) for coverage (optional)")
    parser.add_argument("--news-index", type=Path, nargs="+",
                        help="Vendor news index JSONL (symbol, published_at) for attention "
                             "counts on the vendor's full list (optional)")
    parser.add_argument("--symbols", nargs="+", required=True, help="Stocks, e.g. AAPL MSFT")
    times = parser.add_mutually_exclusive_group(required=True)
    times.add_argument("--as-of", nargs="+", help="Snapshot cutoff(s), ISO-8601 with timezone")
    times.add_argument("--as-of-file", type=Path, help="File with one cutoff per line")
    parser.add_argument("--window-hours", type=int, default=24)
    parser.add_argument("--out-dir", type=Path, default=Path("data/runs"))
    parser.add_argument("--store", type=Path, default=Path("data/store.sqlite"))
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Bedrock model ID")
    parser.add_argument("--region", default="us-east-1", help="Bedrock region")
    parser.add_argument("--budget-usd", type=float, default=25.0, help="Total spend cap")
    parser.add_argument("--price-in", type=float, help="USD per 1M input tokens (unknown models)")
    parser.add_argument("--price-out", type=float, help="USD per 1M output tokens")
    parser.add_argument("--max-concurrency", type=int, default=8)
    parser.add_argument("--samples", type=int, default=3,
                        help="Times each LLM question is asked (majority vote)")
    parser.add_argument("--temperature", default="0",
                        help='Sampling temperature, or "default" for the model default')
    parser.add_argument("--strict", action="store_true",
                        help="Stop on the first invalid answer instead of quarantining")
    parser.add_argument("--stub", action="store_true", help="Offline keyword stub, no Bedrock")
    args = parser.parse_args(argv)

    try:
        raw = args.as_of if args.as_of else [
            line.strip() for line in args.as_of_file.read_text().splitlines() if line.strip()
        ]
        cutoffs = sorted({_parse_time(value) for value in raw})
        documents = latest_documents(_read_jsonl(args.input))
        events = _read_jsonl(args.events)
        news_index = _read_jsonl(args.news_index)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"market-sentiment: {exc}\n")
    if args.max_concurrency < 1 or args.window_hours < 1 or args.samples < 1:
        parser.error("--max-concurrency, --window-hours and --samples must be at least 1")
    try:
        temperature = None if args.temperature == "default" else float(args.temperature)
    except ValueError:
        parser.error('--temperature must be a number or "default"')
    if (args.price_in is None) != (args.price_out is None):
        parser.error("give both --price-in and --price-out, or neither")

    store = Store(args.store)
    tracer = Tracer()
    if args.stub:
        model = StubAgentModel()
    else:
        prices = (args.price_in, args.price_out) if args.price_in is not None else None
        try:
            model = BedrockAgentModel(
                store, args.model, budget_usd=args.budget_usd, region=args.region, prices=prices,
                temperature=temperature, tracer=tracer,
            )
        except ValueError as exc:
            parser.exit(2, f"market-sentiment: {exc}\n")
    graph = build_graph(model, samples=args.samples, strict=args.strict)
    model_name = graph_model_name(model, args.samples)
    spent_before = store.spent_usd()

    # Oldest first, so each snapshot's change-over-time can read the previous one.
    for as_of in cutoffs:
        like_for_like = dict(before=as_of, window_hours=args.window_hours, model=model_name,
                             rules_version=RULES_VERSION, prompt_version=PROMPT_VERSION)
        history = store.history(**like_for_like)
        macro_history = store.macro_history(**like_for_like)
        try:
            result = graph.invoke(
                {
                    "documents": documents,
                    "events": events,
                    "as_of": as_of,
                    "window_hours": args.window_hours,
                    "symbols": args.symbols,
                    "history": history,
                    "macro_history": macro_history,
                    "news_index": news_index,
                },
                config={"max_concurrency": args.max_concurrency,
                        "callbacks": [TraceCallback(tracer)]},
            )
        except (BudgetExceeded, ValueError) as exc:
            parser.exit(2, f"market-sentiment: {as_of.isoformat()}: {exc}\n")
        out = args.out_dir / as_of.strftime("%Y%m%dT%H%M%SZ")
        out.mkdir(parents=True, exist_ok=True)
        measurements = sorted(result["measurements"], key=lambda m: (m.symbol, m.document_id))
        relations = sorted(result.get("relations", []), key=lambda r: (r.story_id, r.other_id))
        _write_jsonl(out / "measurements.jsonl", measurements)
        groupings = sorted(result.get("groupings", []),
                           key=lambda g: (g.symbol, g.document_ids))
        _write_jsonl(out / "groupings.jsonl", groupings)
        _write_jsonl(out / "stories.jsonl", result["stories"])
        _write_jsonl(out / "relations.jsonl", relations)
        _write_jsonl(out / "snapshots.jsonl", result["results"])
        macro_measurements = sorted(result.get("macro_measurements", []),
                                    key=lambda m: m.document_id)
        _write_jsonl(out / "macro_measurements.jsonl", macro_measurements)
        _write_jsonl(out / "macro_snapshots.jsonl", result.get("macro_snapshots", []))
        quarantined = sorted(result.get("quarantined", []),
                             key=lambda q: (q.symbol, q.stage, q.document_ids))
        _write_jsonl(out / "quarantine.jsonl", quarantined)
        Tracer.write(out / "trace.jsonl", tracer.take())
        for snap in result["results"]:
            store.save_snapshot(snap, PROMPT_VERSION)
        for snap in result.get("macro_snapshots", []):
            store.save_macro_snapshot(snap, PROMPT_VERSION)
        print(
            f"{as_of.isoformat()}: {len(measurements)} measurements, "
            f"{len(macro_measurements)} Fed measurements, "
            f"{len(result['stories'])} stories, {len(result['results'])} snapshots, "
            f"{len(quarantined)} quarantined -> {out}"
        )
    print(
        f"Bedrock spend this run ${store.spent_usd() - spent_before:.4f}, "
        f"total ${store.spent_usd():.4f} of ${args.budget_usd:.2f} cap ({model_name})"
    )
    store.close()


if __name__ == "__main__":
    main()
