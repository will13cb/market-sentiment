"""Archive storage: append-only, never rewritten.

Two backends with the same interface:

- `LocalArchive`: files under a directory (the public `archive` branch). Appends to
  `raw/<source>/<day>.jsonl`, `documents/<day>.jsonl`, `events/<day>.jsonl` and
  `index/<source>_seen.txt`, where `<day>` is the UTC fetch date.
- `S3Archive`: a private bucket for licensed text (ADR 0016). Every write is a new object,
  `<source>/<kind>/<run>-<n>.jsonl`, sent with `If-None-Match: *` so S3 itself refuses an
  overwrite.

Collectors hand over one `Batch` at a time, so a crash keeps everything written so far.
"""

import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from ..models import Document, KnownEvent


@dataclass
class Batch:
    raw: list[dict] = field(default_factory=list)
    documents: list[Document] = field(default_factory=list)
    events: list[KnownEvent] = field(default_factory=list)
    ids: list[str] = field(default_factory=list)  # source IDs now collected (for dedup)

    def lines(self) -> dict[str, list[str]]:
        return {
            "raw": [json.dumps(r, sort_keys=True, ensure_ascii=False) for r in self.raw],
            "documents": [d.model_dump_json(exclude_none=True) for d in self.documents],
            "events": [e.model_dump_json() for e in self.events],
        }


class LocalArchive:
    def __init__(self, root: Path):
        self.root = Path(root)

    def _seen_path(self, source: str) -> Path:
        return self.root / "index" / f"{source}_seen.txt"

    def seen(self, source: str) -> set[str]:
        path = self._seen_path(source)
        if not path.exists():
            return set()
        return {line.strip() for line in path.read_text().splitlines() if line.strip()}

    def _append(self, path: Path, lines: list[str]) -> None:
        if not lines:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as handle:
            for line in lines:
                handle.write(line + "\n")

    def write(self, source: str, batch: Batch, fetched_at: datetime) -> None:
        day = fetched_at.astimezone(UTC).strftime("%Y-%m-%d")
        lines = batch.lines()
        self._append(self.root / "raw" / source / f"{day}.jsonl", lines["raw"])
        self._append(self.root / "documents" / f"{day}.jsonl", lines["documents"])
        self._append(self.root / "events" / f"{day}.jsonl", lines["events"])
        self._append(self._seen_path(source), batch.ids)

    def write_index(self, source: str, rows: list[dict], fetched_at: datetime) -> None:
        day = fetched_at.astimezone(UTC).strftime("%Y-%m-%d")
        self._append(self.root / "vendor_index" / f"{source}-{day}.jsonl",
                     [json.dumps(r, sort_keys=True) for r in rows])


class S3Archive:
    def __init__(self, bucket: str, client=None, run_id: str | None = None):
        self.bucket = bucket
        self.client = client or s3_client()
        self.run_id = run_id or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        self._seq = 0

    def _keys(self, prefix: str) -> list[str]:
        keys, token = [], None
        while True:
            kwargs = {"Bucket": self.bucket, "Prefix": prefix}
            if token:
                kwargs["ContinuationToken"] = token
            page = self.client.list_objects_v2(**kwargs)
            keys += [item["Key"] for item in page.get("Contents", [])]
            if not page.get("IsTruncated"):
                return sorted(keys)
            token = page["NextContinuationToken"]

    def _read(self, key: str) -> str:
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read().decode()

    @staticmethod
    def run_of(key: str) -> str:
        """`news/documents/20261128T180641Z-0003.jsonl` -> `20261128T180641Z`."""
        return key.rsplit("/", 1)[-1].rsplit("-", 1)[0]

    def retired(self, source: str) -> set[str]:
        """Runs marked as superseded (append-only markers under `<source>/retired/`)."""
        return {
            line.split()[0]
            for key in self._keys(f"{source}/retired/")
            for line in self._read(key).splitlines()
            if line.strip()
        }

    def retire(self, source: str, runs: list[str], reason: str) -> None:
        """Mark earlier runs as superseded. Nothing is deleted or overwritten: pull and
        seen() skip retired runs, and the marker records why."""
        body = "".join(f"{run} {reason}\n" for run in runs)
        self.client.put_object(Bucket=self.bucket, Key=f"{source}/retired/{self.run_id}.txt",
                               Body=body.encode(), IfNoneMatch="*")

    def inbox(self, source: str) -> list[tuple[str, str]]:
        """(file name, text) for files uploaded by hand to `inbox/<source>/`."""
        return [(key.rsplit("/", 1)[-1], self._read(key))
                for key in self._keys(f"inbox/{source}/") if not key.endswith("/")]

    def seen(self, source: str) -> set[str]:
        retired = self.retired(source)
        return {
            line.strip()
            for key in self._keys(f"{source}/index/")
            if self.run_of(key) not in retired
            for line in self._read(key).splitlines()
            if line.strip()
        }

    def write(self, source: str, batch: Batch, fetched_at: datetime) -> None:
        self._seq += 1
        lines = batch.lines() | {"index": batch.ids}
        for kind, rows in lines.items():
            if not rows:
                continue
            suffix = "txt" if kind == "index" else "jsonl"
            self.client.put_object(
                Bucket=self.bucket,
                Key=f"{source}/{kind}/{self.run_id}-{self._seq:04d}.{suffix}",
                Body="\n".join(rows).encode() + b"\n",
                IfNoneMatch="*",  # never overwrite: S3 rejects the write if the key exists
            )

    def write_index(self, source: str, rows: list[dict], fetched_at: datetime) -> None:
        """Vendor item index (IDs and times only) as one immutable object per run."""
        if rows:
            self.client.put_object(
                Bucket=self.bucket, Key=f"{source}/vendor_index/{self.run_id}.jsonl",
                Body="".join(json.dumps(r, sort_keys=True) + "\n" for r in rows).encode(),
                IfNoneMatch="*")

    def read_lines(self, kind: str) -> dict[str, list[str]]:
        """All lines of one kind ("documents" or "events"), grouped by source."""
        out: dict[str, list[str]] = {}
        retired: dict[str, set[str]] = {}
        for key in self._keys(""):
            parts = key.split("/")
            if len(parts) == 3 and parts[1] == kind:
                if parts[0] not in retired:
                    retired[parts[0]] = self.retired(parts[0])
                if self.run_of(key) in retired[parts[0]]:
                    continue
                out.setdefault(parts[0], []).extend(
                    line for line in self._read(key).splitlines() if line.strip()
                )
        return out


def s3_client():
    """S3 client from ARCHIVE_* variables, kept apart from any other AWS_* credentials."""
    import boto3

    return boto3.client(
        "s3",
        region_name=os.environ.get("ARCHIVE_REGION", "us-east-1"),
        aws_access_key_id=os.environ.get("ARCHIVE_AWS_ACCESS_KEY_ID"),
        aws_secret_access_key=os.environ.get("ARCHIVE_AWS_SECRET_ACCESS_KEY"),
    )


def open_archive(target: str):
    """`s3://bucket` or a local directory path."""
    if target.startswith("s3://"):
        return S3Archive(target.removeprefix("s3://").strip("/"))
    return LocalArchive(Path(target))
