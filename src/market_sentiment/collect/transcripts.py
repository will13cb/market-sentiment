"""Earnings-call transcripts (Motley Fool pages): fetch a short URL list once, or import files.

Licensed text: archived only to the private S3 bucket, never the public repository. Each
transcript is split into prepared remarks and Q&A, then into sections agents can read.

Input list (`config/transcripts.txt`), one per line:  TICKER URL [YYYY-MM-DD]
Fallbacks: files named TICKER_YYYY-MM-DD.txt or .html with pasted text, from a local
folder (`--from-dir`) or from the bucket's `inbox/transcripts/` folder (`--from-inbox`),
for example transcripts taken from a company's investor-relations site.
"""

import hashlib
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from ..models import Document
from .edgar import html_to_text
from .storage import Batch
from .text import split_sections

EASTERN = ZoneInfo("America/New_York")
PARSER_VERSION = "fool-2"  # bump when extraction changes; retire the old runs (ADR 0016)
QA_HEADING = re.compile(r"^\s*(Questions?\s*(?:&|and)\s*Answers?)\s*:?\s*$", re.I | re.M)
PREPARED_HEADING = re.compile(r"^\s*Prepared\s+Remarks\s*:?\s*$", re.I | re.M)
END_HEADING = re.compile(r"^\s*(Call\s+participants|Duration:)\s*:?", re.I | re.M)
# Fool pages: navigation, then the site's own summary (takeaways, risks, glossary), then
# the transcript after this line, then a disclaimer. Only the transcript is the call.
BODY_START = re.compile(r"^\s*Full Conference Call Transcript\s*$", re.I | re.M)
BODY_END = re.compile(r"^\s*(Read Next|This article is a transcript of this conference call)",
                      re.I | re.M)
# Without a heading, Q&A starts where the operator calls the first question, or else where
# any speaker (for example investor relations) hands over to questions.
QA_OPERATOR = re.compile(r"^\s*Operator\s*:.*\b(first|next)\s+question", re.I | re.M)
QA_SPEAKER = re.compile(
    r"^\s*[^:\n]{2,40}:.*\b(first question|next question|go to questions|turn to questions)",
    re.I | re.M)
CALL_TIME = re.compile(
    r"([A-Z][a-z]{2,8})\.? (\d{1,2}), (\d{4}),? (?:at )?(\d{1,2}):(\d{2}) ?([ap])\.?m\.? ET")


def parse_list(text: str) -> list[dict]:
    rows = []
    for line in text.splitlines():
        parts = line.split("#", 1)[0].split()
        if len(parts) >= 2:
            rows.append({"ticker": parts[0].upper(), "url": parts[1],
                         "date": parts[2] if len(parts) > 2 else None})
    return rows


def call_time(text: str, fallback_date: str | None) -> datetime:
    match = CALL_TIME.search(text)
    if match:
        month, day, year, hour, minute, half = match.groups()
        hour = int(hour) % 12 + (12 if half.lower() == "p" else 0)
        month_dt = datetime.strptime(month[:3], "%b")
        local = datetime(int(year), month_dt.month, int(day), hour, int(minute), tzinfo=EASTERN)
        return local.astimezone(UTC)
    if fallback_date:  # date only: assume an after-close call at 17:00 ET
        local = datetime.fromisoformat(fallback_date).replace(hour=17, tzinfo=EASTERN)
        return local.astimezone(UTC)
    raise ValueError("no call date found; add YYYY-MM-DD after the URL")


def transcript_body(text: str) -> str:
    """The call itself: between Fool's "Full Conference Call Transcript" line and its
    closing disclaimer, when the page has them; otherwise the whole text."""
    start = BODY_START.search(text)
    if start:
        text = text[start.end():]
        end = BODY_END.search(text)
        text = text[: end.start()] if end else text
    return text.strip()


def split_transcript(text: str) -> dict[str, str]:
    """{"prepared": ..., "qa": ...} using the page's section headings when present, else
    the operator's first-question line."""
    text = transcript_body(text)
    end = END_HEADING.search(text)
    qa = QA_HEADING.search(text) or QA_OPERATOR.search(text) or QA_SPEAKER.search(text)
    if qa and qa.re is not QA_HEADING:  # keep the operator's line with the Q&A
        qa_start, qa_end = qa.start(), qa.start()
    elif qa:
        qa_start, qa_end = qa.start(), qa.end()
    prepared = PREPARED_HEADING.search(text)
    start = prepared.end() if prepared and (not qa or prepared.end() <= qa_start) else 0
    if qa:
        stop = end.start() if end and end.start() > qa_end else len(text)
        return {"prepared": text[start:qa_start].strip(), "qa": text[qa_end:stop].strip()}
    return {"prepared": text[start:].strip(), "qa": ""}


FILE_NAME = re.compile(r"([A-Za-z.]+)_(\d{4}-\d{2}-\d{2})\.(txt|html?)")
DEFAULT_SOURCE = "motley-fool-transcript"
ID_PREFIX = {DEFAULT_SOURCE: "fool"}  # other sources use their own name: company-ir:XOM:...


def documents_for(ticker: str, text: str, url: str | None, published: datetime,
                  source: str = DEFAULT_SOURCE) -> list[Document]:
    stamp = published.astimezone(EASTERN).date().isoformat()
    event_id = f"call:{ticker}:{stamp}"
    documents = []
    for part, body in split_transcript(text).items():
        for n, section in enumerate(split_sections(body), start=1):
            documents.append(Document(
                document_id=f"{ID_PREFIX.get(source, source)}:{ticker}:{stamp}:{part}-{n}",
                text=section, source=source, source_type="transcript",
                published_at=published, observed_at=published, symbols=[ticker],
                event_ids=[event_id], url=url, collection="replay", section=part,
            ))
    return documents


def collect(rows: list[dict], archive, web, *, delay: float = 10.0,
            now: Callable[[], datetime] = lambda: datetime.now(UTC),
            sleep: Callable[[float], None] = time.sleep,
            log: Callable[[str], None] = print) -> dict[str, int]:
    seen = archive.seen("transcripts")
    counts = {"transcripts": 0, "documents": 0, "failed": 0}
    for i, row in enumerate(rows):
        if row["url"] in seen:
            continue
        if i:
            sleep(delay)  # one slow, polite fetch per page
        try:
            body = web.get(row["url"])
            text = html_to_text(body.decode("utf-8", "replace"))
            documents = documents_for(row["ticker"], text, row["url"],
                                      call_time(text, row["date"]))
        except Exception as exc:
            counts["failed"] += 1
            log(f"{row['ticker']} {row['url']}: failed ({type(exc).__name__}: {exc}); "
                "paste the text into a file and use --from-dir")
            continue
        fetched_at = now()
        archive.write("transcripts", Batch(
            raw=[{"source_id": row["url"], "ticker": row["ticker"],
                  "fetched_at": fetched_at.isoformat(), "sections": len(documents),
                  "parser": PARSER_VERSION,
                  "sha256": hashlib.sha256(body).hexdigest()}],
            documents=documents, ids=[row["url"]],
        ), fetched_at)
        counts["transcripts"] += 1
        counts["documents"] += len(documents)
        log(f"{row['ticker']} {documents[0].published_at.date()}: {len(documents)} sections")
    return counts


def import_files(files, archive, *, source: str, origin: str,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC),
                 log: Callable[[str], None] = print) -> dict[str, int]:
    """Import pasted transcripts given as (file name, text) pairs. Names must look like
    TICKER_YYYY-MM-DD.txt or .html; others are skipped. `origin` prefixes the ID used to
    remember what was imported (`file:` for a local folder, `inbox:` for the bucket)."""
    seen = archive.seen("transcripts")
    counts = {"transcripts": 0, "documents": 0}
    for name, raw in sorted(files):
        match = FILE_NAME.fullmatch(name)
        source_id = f"{origin}:{name}"
        if not match or source_id in seen:
            continue
        text = html_to_text(raw) if match.group(3).startswith("htm") else raw
        documents = documents_for(match.group(1).upper(), text, None,
                                  call_time(text, match.group(2)), source=source)
        fetched_at = now()
        archive.write("transcripts", Batch(
            raw=[{"source_id": source_id, "imported_at": fetched_at.isoformat(),
                  "source": source, "sections": len(documents), "parser": PARSER_VERSION,
                  "sha256": hashlib.sha256(raw.encode()).hexdigest()}],
            documents=documents, ids=[source_id],
        ), fetched_at)
        counts["transcripts"] += 1
        counts["documents"] += len(documents)
        log(f"{name}: {len(documents)} sections ({source})")
    return counts


def import_dir(folder: Path, archive, *, source: str = DEFAULT_SOURCE,
               now: Callable[[], datetime] = lambda: datetime.now(UTC),
               log: Callable[[str], None] = print) -> dict[str, int]:
    """Import pasted transcripts from a local folder."""
    files = [(p.name, p.read_text(errors="replace")) for p in folder.glob("*") if p.is_file()]
    return import_files(files, archive, source=source, origin="file", now=now, log=log)


def import_inbox(archive, *, source: str = "company-ir",
                 now: Callable[[], datetime] = lambda: datetime.now(UTC),
                 log: Callable[[str], None] = print) -> dict[str, int]:
    """Import transcripts uploaded to the bucket's `inbox/transcripts/` folder. The inbox
    files stay where they are; what was imported is remembered in the index."""
    files = archive.inbox("transcripts")
    return import_files(files, archive, source=source, origin="inbox", now=now, log=log)
