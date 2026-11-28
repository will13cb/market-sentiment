"""Command line for collectors: `market-sentiment-collect edgar ...`."""

import argparse
import json
import os
import sys
from pathlib import Path

from .edgar import Archive, Http, collect


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Collect real documents into the archive")
    sub = parser.add_subparsers(dest="source", required=True)
    edgar = sub.add_parser("edgar", help="SEC EDGAR 8-K filings")
    edgar.add_argument("--universe", type=Path, default=Path("config/universe.json"))
    edgar.add_argument("--archive-dir", type=Path, default=Path("archive"))
    edgar.add_argument("--lookback-days", type=int, default=7)
    args = parser.parse_args(argv)

    user_agent = os.environ.get("SEC_USER_AGENT", "").strip()
    if not user_agent:
        parser.exit(2, "market-sentiment-collect: set SEC_USER_AGENT, e.g. "
                       '"market-sentiment research you@example.com"\n')
    try:
        http = Http(user_agent)
        universe = json.loads(args.universe.read_text())["companies"]
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(2, f"market-sentiment-collect: {exc}\n")
    counts = collect(universe, Archive(args.archive_dir), http,
                     lookback_days=args.lookback_days,
                     log=lambda line: print(line, file=sys.stderr))
    print(json.dumps(counts))


if __name__ == "__main__":
    main()
