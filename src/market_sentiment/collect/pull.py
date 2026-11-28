"""`market-sentiment-archive pull`: bring archived documents here for scoring.

- From the private S3 bucket: every source's documents and events, deduplicated by ID,
  into `<out>/s3/<source>/documents.jsonl` and `events.jsonl`.
- From the public `archive` branch: `documents/`, `events/` and `windows.json`, extracted
  with git into `<out>/public/`.

Then score with: market-sentiment --input data/archive/*/*/documents*.jsonl ...
"""

import argparse
import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

from .storage import S3Archive


def _dedupe(lines: list[str], key: str) -> list[str]:
    seen, out = set(), []
    for line in lines:
        record_id = json.loads(line).get(key)
        if record_id not in seen:
            seen.add(record_id)
            out.append(line)
    return out


def pull_s3(archive: S3Archive, out: Path) -> dict[str, int]:
    counts = {}
    for kind, key in (("documents", "document_id"), ("events", "event_id"),
                      ("vendor_index", "source_id")):
        for source, lines in archive.read_lines(kind).items():
            path = out / "s3" / source / f"{kind}.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            rows = _dedupe(lines, key)
            path.write_text("".join(line + "\n" for line in rows))
            counts[f"{source}.{kind}"] = len(rows)
    return counts


def pull_git(branch: str, out: Path, remote: str = "origin") -> int:
    subprocess.run(["git", "fetch", "--quiet", remote, branch], check=True)
    listing = subprocess.run(["git", "ls-tree", "-r", "--name-only", "FETCH_HEAD"],
                             check=True, capture_output=True, text=True).stdout.split()
    wanted = [p for p in listing if p.startswith(("documents/", "events/")) or p == "windows.json"]
    if not wanted:
        return 0
    tar = subprocess.run(["git", "archive", "FETCH_HEAD", *wanted], check=True,
                         capture_output=True).stdout
    target = out / "public"
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(tar)) as archive:
        archive.extractall(target, filter="data")
    return len(wanted)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Pull archived documents for scoring")
    sub = parser.add_subparsers(dest="command", required=True)
    pull = sub.add_parser("pull")
    pull.add_argument("--out", type=Path, default=Path("data/archive"))
    pull.add_argument("--bucket", default=os.environ.get("ARCHIVE_BUCKET", "amzn-s3-ns-bucket7"),
                      help="Private S3 bucket; empty string to skip")
    pull.add_argument("--git-branch", default="archive", help="Public archive branch; '' skips")
    args = parser.parse_args(argv)
    result = {}
    if args.bucket:
        result |= pull_s3(S3Archive(args.bucket), args.out)
    if args.git_branch:
        result["public_files"] = pull_git(args.git_branch, args.out)
    print(json.dumps(result), file=sys.stdout)


if __name__ == "__main__":
    main()
