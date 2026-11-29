"""SEC EDGAR 8-K collector: fetch, convert to the input contract, archive append-only.

Standard library only, so it runs anywhere (GitHub Actions, a laptop, a cloud session).

Timestamps:
- `published_at` is the filing's "Accepted" time from its index page. EDGAR states it in
  Eastern time; it is converted to UTC. The submissions JSON's `acceptanceDateTime` is
  kept in the provenance record for comparison, not used.
- `observed_at` is when this collector fetched the filing. It is the honest answer to
  "when could we have known?", and it can only be recorded live.

Storage goes through `storage.py` (LocalArchive for the public archive branch). Window
mode backfills past windows as replay data (ADR 0016).
"""

import gzip
import hashlib
import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from typing import Callable
from zoneinfo import ZoneInfo

from ..models import Document, KnownEvent
from .storage import Batch

SEC_ARCHIVES = "https://www.sec.gov/Archives/edgar/data"
SEC_SUBMISSIONS = "https://data.sec.gov/submissions"
EASTERN = ZoneInfo("America/New_York")
FORMS = {"8-K", "8-K/A"}
TEXT_MAX_CHARS = 8000
MIN_INTERVAL_SECONDS = 0.15  # stays under SEC's 10 requests per second

# Known-event type from the 8-K items, first match wins. Item 1.01 (material agreement)
# is often a credit agreement, not M&A, so it maps to "other".
ITEM_EVENT_TYPES = [("2.02", "earnings"), ("2.01", "m_and_a")]


# --- HTTP ---------------------------------------------------------------------------


class Http:
    """Polite fetcher: identifying User-Agent, throttled, retries on 429 and 5xx."""

    def __init__(self, user_agent: str, retries: int = 4, sleep: Callable = time.sleep,
                 min_interval: float = MIN_INTERVAL_SECONDS, require_contact: bool = True,
                 headers: dict | None = None):
        if require_contact and (not user_agent or "@" not in user_agent):
            raise ValueError("SEC_USER_AGENT must name the requester and a contact email")
        self.user_agent, self.retries, self.sleep = user_agent, retries, sleep
        self.min_interval, self.headers = min_interval, headers or {}
        self._last = 0.0

    def get(self, url: str) -> bytes:
        for attempt in range(self.retries + 1):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                self.sleep(wait)
            self._last = time.monotonic()
            request = urllib.request.Request(
                url,
                headers={"User-Agent": self.user_agent, "Accept-Encoding": "gzip"}
                | self.headers,
            )
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    body = response.read()
                    if response.headers.get("Content-Encoding") == "gzip":
                        body = gzip.decompress(body)
                    return body
            except urllib.error.HTTPError as exc:
                if exc.code not in (429, 500, 502, 503, 504) or attempt == self.retries:
                    raise
            except urllib.error.URLError:
                if attempt == self.retries:
                    raise
            self.sleep(2**attempt)
        raise RuntimeError("unreachable")


# --- HTML to text -------------------------------------------------------------------


class _TextExtractor(HTMLParser):
    BLOCK = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "td"}
    SKIP = {"script", "style", "head", "title", "ix:header"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden_depth = 0
        self.stack: list[bool] = []

    def handle_starttag(self, tag, attrs):
        style = (dict(attrs).get("style") or "").replace(" ", "").lower()
        hidden = tag in self.SKIP or "display:none" in style
        if tag not in {"br", "img", "hr", "meta", "link", "input"}:
            self.stack.append(hidden)
            self.hidden_depth += hidden
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"br", "img", "hr", "meta", "link", "input"}:
            return
        if self.stack:
            self.hidden_depth -= self.stack.pop()
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.hidden_depth == 0:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    text = "".join(parser.parts).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def trim_to_items(text: str) -> str:
    """Drop the 8-K cover page: start at the first "Item N.NN" heading if there is one."""
    match = re.search(r"\bItem\s+\d\.\d\d\b", text)
    return text[match.start():] if match else text


# --- Filing index page ---------------------------------------------------------------


@dataclass
class FilingIndex:
    accepted_at: datetime  # UTC
    documents: list[dict] = field(default_factory=list)  # {"type", "href", "description"}


class _IndexParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text: list[str] = []
        self.rows: list[list[tuple[str, str | None]]] = []
        self._row: list[tuple[str, str | None]] | None = None
        self._cell: list[str] | None = None
        self._href: str | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag == "td" and self._row is not None:
            self._cell, self._href = [], None
        elif tag == "a" and self._cell is not None:
            self._href = dict(attrs).get("href")

    def handle_endtag(self, tag):
        if tag == "td" and self._row is not None and self._cell is not None:
            self._row.append(("".join(self._cell).strip(), self._href))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        self.text.append(data)
        if self._cell is not None:
            self._cell.append(data)


def parse_filing_index(html: str) -> FilingIndex:
    parser = _IndexParser()
    parser.feed(html)
    page = " ".join(" ".join(parser.text).split())
    match = re.search(r"Accepted\s+(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", page)
    if not match:
        raise ValueError("filing index page has no Accepted timestamp")
    accepted = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=EASTERN)
    documents = []
    for row in parser.rows:
        # Document rows: Seq | Description | Document (link) | Type | Size
        if len(row) >= 4 and row[2][1]:
            documents.append(
                {"description": row[1][0], "href": row[2][1], "type": row[3][0].upper()}
            )
    return FilingIndex(accepted_at=accepted.astimezone(UTC), documents=documents)


# --- Collector ----------------------------------------------------------------------


def _event_type(items: str) -> str:
    present = {i.strip() for i in items.split(",") if i.strip()}
    return next((kind for item, kind in ITEM_EVENT_TYPES if item in present), "other")


def _cap(text: str) -> tuple[str, bool]:
    return (text[:TEXT_MAX_CHARS], True) if len(text) > TEXT_MAX_CHARS else (text, False)


def _absolute(href: str) -> str:
    """The document's own URL. Index pages link inline-XBRL documents through the browser
    viewer (`/ix?doc=/Archives/...`), whose page has no filing text, only a JavaScript
    notice; the file itself is the `doc` path."""
    if "/ix?doc=" in href:
        href = href.split("/ix?doc=", 1)[1]
    return href if href.startswith("http") else f"https://www.sec.gov{href}"


PLACEHOLDER = "enable JavaScript to use the EDGAR Inline XBRL Viewer"


def is_placeholder(text: str) -> bool:
    """The EDGAR viewer's page instead of a filing (28 of 66 filings before 2026-11-29)."""
    return PLACEHOLDER in text and len(text) < 500


Window = tuple[datetime, datetime]  # inclusive date range, UTC midnight bounds


def company_ciks(company: dict) -> list[int]:
    """The company's CIK, then any `former_ciks`. A company that re-registers (ExxonMobil
    moved its filings to ExxonMobil Holdings Corp. in 2026) files under a new CIK, so both
    are read."""
    return [int(company["cik"]), *(int(k) for k in company.get("former_ciks", []))]


def collect(
    universe: list[dict],
    archive,
    http: Http,
    *,
    lookback_days: int = 7,
    windows: dict[str, list[Window]] | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    log: Callable[[str], None] = print,
) -> dict[str, int]:
    """Fetch new 8-K filings into the archive.

    Live mode (default): filings from the last `lookback_days`, observed_at = fetch time.
    Window mode (`windows` per ticker): filings dated inside those past windows, marked
    `collection="replay"` with observed_at = published_at (ADR 0016).
    """
    seen = archive.seen("edgar")
    counts = {"filings": 0, "documents": 0, "skipped": 0}
    for company, cik in ((c, k) for c in universe for k in company_ciks(c)):
        ticker = company["ticker"].upper()
        if windows is not None and not windows.get(ticker):
            continue
        submissions = json.loads(http.get(f"{SEC_SUBMISSIONS}/CIK{cik:010d}.json"))
        recent = submissions["filings"]["recent"]
        cutoff = now().date() - timedelta(days=lookback_days)
        for i, form in enumerate(recent["form"]):
            accession = recent["accessionNumber"][i]
            if form not in FORMS or accession in seen:
                continue
            filed = datetime.fromisoformat(recent["filingDate"][i]).date()
            if windows is None:
                if filed < cutoff:
                    continue
            elif not any(a.date() <= filed <= b.date() for a, b in windows[ticker]):
                continue
            folder = f"{SEC_ARCHIVES}/{cik}/{accession.replace('-', '')}"
            index_url = f"{folder}/{accession}-index.htm"
            index = parse_filing_index(http.get(index_url).decode("utf-8", "replace"))
            fetched_at = now()
            replay = windows is not None
            event_id = f"sec:{accession}"
            documents, provenance = [], []
            wanted = [
                d for d in index.documents
                if d["type"] in FORMS or d["type"].startswith("EX-99")
            ]
            for doc in wanted:
                url = _absolute(doc["href"])
                if not url.lower().endswith((".htm", ".html", ".txt")):
                    continue
                body = http.get(url)
                raw = body.decode("utf-8", "replace")
                text = html_to_text(raw) if not url.lower().endswith(".txt") else raw
                is_main = doc["type"] in FORMS
                if is_main:
                    text = trim_to_items(text)
                text, truncated = _cap(text.strip())
                if is_placeholder(text):
                    log(f"{ticker} {accession} {doc['type']}: viewer page, not the filing")
                    text = ""
                provenance.append({"type": doc["type"], "url": url, "chars": len(text),
                                   "truncated": truncated,
                                   "sha256": hashlib.sha256(body).hexdigest()})
                if not text:
                    continue
                suffix = "" if is_main else ":" + doc["type"].lower().replace(".", "-")
                documents.append(
                    Document(
                        document_id=f"sec:{accession}{suffix}",
                        text=text,
                        source="sec-8k" if is_main else "sec-8k-exhibit",
                        source_type="filing",
                        published_at=index.accepted_at,
                        observed_at=index.accepted_at if replay else fetched_at,
                        symbols=[ticker],
                        event_ids=[event_id],
                        url=url,
                        collection="replay" if replay else "live",
                    )
                )
            if not documents:
                counts["skipped"] += 1
                log(f"{ticker} {accession}: no readable documents, skipped")
                continue
            items = recent.get("items", [""] * len(recent["form"]))[i] or ""
            archive.write("edgar", Batch(
                raw=[{
                    "accession": accession, "cik": cik, "ticker": ticker, "form": form,
                    "items": items, "filing_date": recent["filingDate"][i],
                    "accepted_at": index.accepted_at.isoformat(),
                    "submissions_acceptance_datetime": recent.get(
                        "acceptanceDateTime", [None] * (i + 1))[i],
                    "index_url": index_url, "fetched_at": fetched_at.isoformat(),
                    "collection": "replay" if replay else "live",
                    "documents": provenance,
                }],
                documents=documents,
                events=[KnownEvent(event_id=event_id, symbol=ticker,
                                   event_type=_event_type(items),
                                   available_at=index.accepted_at, source="sec-8k")],
                ids=[accession],
            ), fetched_at)
            seen.add(accession)
            counts["filings"] += 1
            counts["documents"] += len(documents)
            log(f"{ticker} {accession} items={items or '-'}: {len(documents)} documents")
    return counts


def refetch_placeholders(archive, http: Http, *, now: Callable[[], datetime] = lambda:
                         datetime.now(UTC), log: Callable[[str], None] = print) -> dict:
    """Re-download archived filing documents that hold the EDGAR viewer's placeholder
    instead of the filing, from the document's own URL. Append-only: the corrected document
    keeps its ID and times and is written as a new line; readers keep the last version of
    an ID (`models.latest_documents`). A raw line records what was replaced and why."""
    latest = {}
    for path in sorted((archive.root / "documents").glob("*.jsonl")):
        for line in path.read_text().splitlines():
            if line.strip():
                d = Document.model_validate_json(line)
                latest[d.document_id] = d
    bad = [d for d in latest.values() if d.source_type == "filing" and is_placeholder(d.text)]
    counts = {"placeholders": len(bad), "fixed": 0, "still_unreadable": 0}
    for d in bad:
        url = _absolute(d.url.replace("https://www.sec.gov", "")) if d.url else None
        if not url:
            counts["still_unreadable"] += 1
            continue
        body = http.get(url)
        text = html_to_text(body.decode("utf-8", "replace"))
        if d.source == "sec-8k":
            text = trim_to_items(text)
        text, truncated = _cap(text.strip())
        if not text or is_placeholder(text):
            counts["still_unreadable"] += 1
            log(f"{d.document_id}: still no filing text at {url}")
            continue
        fixed = d.model_copy(update={"text": text, "url": url})
        fetched_at = now()
        archive.write("edgar", Batch(raw=[{
            "refetch_of": d.document_id, "reason": "edgar viewer placeholder instead of the "
            "filing", "old_url": d.url, "url": url, "chars": len(text), "truncated": truncated,
            "sha256": hashlib.sha256(body).hexdigest(), "fetched_at": fetched_at.isoformat()}],
            documents=[fixed]), fetched_at)
        counts["fixed"] += 1
        log(f"{d.document_id}: {len(text)} characters from {url}")
    return counts
