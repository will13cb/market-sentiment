import argparse
import csv
import json
from datetime import datetime
from pathlib import Path

from .graph import build_graph
from .models import FeatureRow
from .scorers import BedrockScorer, OpenAIScorer, VaderScorer


def main():
    parser = argparse.ArgumentParser(description="Export timestamped sentiment features for EDMP")
    parser.add_argument("--input", type=Path, required=True, help="UTF-8 document JSONL")
    parser.add_argument("--output", type=Path, default=Path("data/features.csv"))
    parser.add_argument("--evidence", type=Path, default=Path("data/evidence.jsonl"))
    parser.add_argument("--as-of", required=True, help="ISO-8601 cutoff including timezone")
    parser.add_argument("--window-hours", type=int, default=24)
    parser.add_argument("--symbols", nargs="+", required=True, help="EDMP symbols, e.g. SPY QQQ")
    parser.add_argument("--scorer", choices=["vader", "openai", "bedrock"], default="vader")
    parser.add_argument("--model", help="OpenAI model or exact Bedrock model ID/profile ARN")
    parser.add_argument("--bedrock-model", choices=["kimi", "claude", "gpt-oss"], default="kimi")
    parser.add_argument("--region", help="AWS region (otherwise use AWS SDK configuration)")
    args = parser.parse_args()
    if args.output.resolve() == args.evidence.resolve():
        parser.error("output and evidence paths must differ")
    if args.input.resolve() in {args.output.resolve(), args.evidence.resolve()}:
        parser.error("output paths must differ from input")
    try:
        documents = [
            json.loads(line) for line in args.input.read_text().splitlines() if line.strip()
        ]
        cutoff = datetime.fromisoformat(args.as_of.replace("Z", "+00:00"))
        if args.scorer == "bedrock":
            scorer = BedrockScorer(args.bedrock_model, args.model, args.region)
        elif args.scorer == "openai":
            scorer = OpenAIScorer(args.model or "gpt-4.1-mini")
        else:
            scorer = VaderScorer()
        result = build_graph(scorer).invoke(
            {
                "documents": documents,
                "as_of": cutoff,
                "window_hours": args.window_hours,
                "symbols": args.symbols,
            }
        )
    except (ValueError, OSError, ImportError) as exc:
        parser.exit(2, f"market-sentiment: {exc}\n")
    for path in (args.output, args.evidence):
        path.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(FeatureRow.model_fields))
        writer.writeheader()
        writer.writerows(row.model_dump(mode="json") for row in result["features"])
    with args.evidence.open("w") as handle:
        for item in result["scored"]:
            handle.write(item.model_dump_json() + "\n")
    print(f"Wrote {len(result['features'])} feature rows and {len(result['scored'])} evidence rows")


if __name__ == "__main__":
    main()
