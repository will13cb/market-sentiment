"""Collectors: `market-sentiment-collect <source> ...`.

Ingestion only. Each source runs on its own and never runs the scoring pipeline, so news
(or any source) can be collected whenever you like. Public-domain sources (edgar, fed,
windows) default to the local `archive` directory (the public `archive` branch). Licensed
sources (news, transcripts, forum) default to the private S3 bucket and are refused for any
local path inside the repository except the git-ignored `data/` folder (ADR 0016).
"""

import argparse
import json
import os
import sys
from pathlib import Path

from . import edgar, fed, forum, news, transcripts, windows
from .storage import LocalArchive, open_archive

DEFAULT_BUCKET = "amzn-s3-ns-bucket7"
PUBLIC_ARCHIVE = "archive"
LICENSED = {"news", "transcripts", "forum"}
WEB_AGENT = "Mozilla/5.0 (compatible; market-sentiment-poc/0.2; research)"
REPO_ROOT = Path(__file__).resolve().parents[3]


def _licensed_target() -> str:
    return f"s3://{os.environ.get('ARCHIVE_BUCKET', DEFAULT_BUCKET)}"


def _check_target(source: str, target: str) -> None:
    if source not in LICENSED or target.startswith("s3://"):
        return
    path = Path(target).resolve()
    inside_repo = REPO_ROOT == path or REPO_ROOT in path.parents
    if inside_repo and (REPO_ROOT / "data") not in [path, *path.parents]:
        raise SystemExit(f"market-sentiment-collect: refusing to write licensed {source} text "
                         f"into the repository ({target}); use s3:// or a path under data/")


def _sec_http() -> edgar.Http:
    agent = os.environ.get("SEC_USER_AGENT", "").strip()
    if not agent:
        sys.stderr.write('market-sentiment-collect: set SEC_USER_AGENT, e.g. '
                         '"market-sentiment research you@example.com"\n')
        raise SystemExit(2)
    return edgar.Http(agent)


def _web(min_interval: float = 1.0) -> edgar.Http:
    return edgar.Http(WEB_AGENT, require_contact=False, min_interval=min_interval)


def _windows(path: Path, tickers: list[str] | None):
    ranges = windows.ticker_ranges(json.loads(path.read_text()))
    return {t: r for t, r in ranges.items() if not tickers or t in {x.upper() for x in tickers}}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Collect real documents into the archive "
                                                 "(ingestion only; no scoring)")
    sub = parser.add_subparsers(dest="source", required=True)

    def add(name, help_text, default_archive):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--archive", default=default_archive,
                       help="Archive target: a directory or s3://bucket")
        return p

    w = add("windows", "Derive earnings and FOMC windows (writes <archive>/windows.json)",
            PUBLIC_ARCHIVE)
    w.add_argument("--universe", type=Path, default=Path("config/universe.json"))
    w.add_argument("--seasons", type=int, default=2)
    w.add_argument("--meetings", type=int, default=4)

    e = add("edgar", "SEC 8-K filings (live, or past windows as replay)", PUBLIC_ARCHIVE)
    e.add_argument("--universe", type=Path, default=Path("config/universe.json"))
    e.add_argument("--lookback-days", type=int, default=7)
    e.add_argument("--windows", type=Path, help="windows.json: backfill these windows (replay)")
    e.add_argument("--archive-dir", dest="archive", help=argparse.SUPPRESS)  # old name

    add("edgar-refetch", "Re-download archived filings that hold the EDGAR viewer's "
        "placeholder instead of the filing (appends corrected versions)", PUBLIC_ARCHIVE)

    f = add("fed", "FOMC statements, press conferences and minutes", PUBLIC_ARCHIVE)
    f.add_argument("--meetings", type=int, default=4)

    n = add("news", "Finnhub company news with full article text", _licensed_target())
    n.add_argument("--windows", type=Path, required=True)
    n.add_argument("--tickers", nargs="+", help="Only these tickers (default: all in windows)")
    n.add_argument("--per-window", type=int, default=15)
    n.add_argument("--index-only", action="store_true",
                   help="Record the vendor's full item list (IDs and times) per window, "
                        "for attention counts; fetches no articles")
    n.add_argument("--live", action="store_true",
                   help="Mark as live (observed_at = fetch time) instead of replay")

    t = add("transcripts", "Earnings-call transcripts from a URL list or pasted files",
            _licensed_target())
    group = t.add_mutually_exclusive_group(required=True)
    group.add_argument("--list", type=Path, help="Lines: TICKER URL [YYYY-MM-DD]")
    group.add_argument("--from-dir", type=Path, help="Files TICKER_YYYY-MM-DD.txt|.html")
    group.add_argument("--from-inbox", action="store_true",
                       help="Same file names, uploaded to the bucket's inbox/transcripts/")
    t.add_argument("--source-label",
                   help="`source` for imported files (default: company-ir for the inbox, "
                        "motley-fool-transcript for --from-dir)")

    r = add("forum", "Reddit posts (Arctic Shift) in the earnings windows", _licensed_target())
    r.add_argument("--windows", type=Path, required=True)
    r.add_argument("--tickers", nargs="+")
    r.add_argument("--per-window", type=int, default=10)

    rc = sub.add_parser("news-reclean", help="Apply the current text cleaner to stored news "
                                             "(no refetch; old runs retired, not deleted)")
    rc.add_argument("--archive", default=_licensed_target(), help="s3://bucket")

    x = sub.add_parser("retire", help="Mark earlier S3 runs of a source as superseded "
                                      "(append-only marker; nothing is deleted)")
    x.add_argument("--archive", default=_licensed_target(), help="s3://bucket")
    x.add_argument("--retire-source", required=True, choices=sorted(LICENSED))
    x.add_argument("--runs", nargs="+", required=True, help="Run IDs, e.g. 20261128T181240Z")
    x.add_argument("--reason", required=True)

    args = parser.parse_args(argv)
    if args.source == "retire":
        archive = open_archive(args.archive)
        if not hasattr(archive, "retire"):
            raise SystemExit("market-sentiment-collect: retire works on s3:// archives only")
        archive.retire(args.retire_source, args.runs, args.reason.replace("\n", " "))
        print(json.dumps({"retired": args.runs, "source": args.retire_source}))
        return
    if args.source == "news-reclean":
        archive = open_archive(args.archive)
        if not hasattr(archive, "retire"):
            raise SystemExit("market-sentiment-collect: news-reclean works on s3:// archives only")
        print(json.dumps(news.reclean(archive, log=lambda line: print(line, file=sys.stderr))))
        return
    _check_target(args.source, args.archive)
    log = lambda line: print(line, file=sys.stderr)  # noqa: E731
    try:
        if args.source == "windows":
            universe = json.loads(args.universe.read_text())["companies"]
            result = windows.build(universe, _sec_http(), _web(), seasons=args.seasons,
                                   meetings=args.meetings)
            out = Path(args.archive) / "windows.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(result, indent=2) + "\n")
            counts = {"tickers": len(result["earnings"]), "fomc": len(result["fomc"])}
        elif args.source == "edgar":
            universe = json.loads(args.universe.read_text())["companies"]
            ranges = _windows(args.windows, None) if args.windows else None
            counts = edgar.collect(universe, open_archive(args.archive), _sec_http(),
                                   lookback_days=args.lookback_days, windows=ranges, log=log)
        elif args.source == "edgar-refetch":
            counts = edgar.refetch_placeholders(open_archive(args.archive), _sec_http(), log=log)
        elif args.source == "fed":
            counts = fed.collect(open_archive(args.archive), _web(0.5),
                                 meetings=args.meetings, log=log)
        elif args.source == "news":
            key = os.environ.get("FINNHUB_API_KEY", "").strip()
            if not key:
                sys.stderr.write("market-sentiment-collect: set FINNHUB_API_KEY\n")
                raise SystemExit(2)
            api = edgar.Http(WEB_AGENT, require_contact=False, min_interval=1.1,
                             headers={"X-Finnhub-Token": key})
            if args.index_only:
                counts = news.index(_windows(args.windows, args.tickers),
                                    open_archive(args.archive), api, log=log)
            else:
                counts = news.collect(_windows(args.windows, args.tickers),
                                      open_archive(args.archive), api, _web(),
                                      per_window=args.per_window, replay=not args.live, log=log)
        elif args.source == "transcripts":
            archive = open_archive(args.archive)
            if args.from_inbox:
                if not hasattr(archive, "inbox"):
                    raise SystemExit("market-sentiment-collect: --from-inbox needs an s3:// archive")
                counts = transcripts.import_inbox(archive, source=args.source_label or "company-ir",
                                                  log=log)
            elif args.from_dir:
                counts = transcripts.import_dir(
                    args.from_dir, archive, log=log,
                    source=args.source_label or transcripts.DEFAULT_SOURCE)
            else:
                counts = transcripts.collect(transcripts.parse_list(args.list.read_text()),
                                             archive, _web(), log=log)
        else:
            counts = forum.collect(_windows(args.windows, args.tickers),
                                   open_archive(args.archive), _web(1.0),
                                   per_window=args.per_window, log=log)
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(2, f"market-sentiment-collect: {exc}\n")
    print(json.dumps(counts))


# Kept for callers that import it from here.
Archive = LocalArchive

if __name__ == "__main__":
    main()
