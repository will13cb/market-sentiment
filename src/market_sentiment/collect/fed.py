"""Federal Reserve FOMC collector: statements, press-conference transcripts, minutes.

Public-domain macro text, archived on the public `archive` branch with the symbol `FED`.
Times (America/New_York): statements 14:00 on the decision day, press conferences 14:30
on the decision day, minutes 14:00 on their release day (from the calendar page; if the
release date can't be read, three weeks after the meeting, marked approximate).
"""

import hashlib
import io
import re
from datetime import UTC, date, datetime, time, timedelta
from typing import Callable
from zoneinfo import ZoneInfo

from ..models import Document, KnownEvent
from .edgar import html_to_text
from .storage import Batch
from .text import between, split_sections

FED = "https://www.federalreserve.gov"
CALENDAR = f"{FED}/monetarypolicy/fomccalendars.htm"
EASTERN = ZoneInfo("America/New_York")


def _eastern(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), EASTERN).astimezone(UTC)


def _ymd(text: str) -> date:
    return datetime.strptime(text, "%Y%m%d").date()


def parse_calendar(html: str) -> list[dict]:
    """Meetings with a statement, newest first: decision date and minutes release date."""
    decisions = sorted({_ymd(d) for d in re.findall(r"monetary(\d{8})a\.htm", html)},
                       reverse=True)
    releases: dict[date, tuple[date, bool]] = {}
    for match in re.finditer(r"fomcminutes(\d{8})\.htm(.{0,400}?)Released ([A-Z][a-z]+ \d{1,2}, \d{4})",
                             html, flags=re.S):
        releases[_ymd(match.group(1))] = (
            datetime.strptime(match.group(3), "%B %d, %Y").date(), True)
    minutes = {_ymd(d) for d in re.findall(r"fomcminutes(\d{8})\.htm", html)}
    meetings = []
    for decision in decisions:
        release = releases.get(decision)
        if release is None and decision in minutes:
            release = (decision + timedelta(days=21), False)
        meetings.append({"decision": decision, "minutes_release": release[0] if release else None,
                         "minutes_release_exact": release[1] if release else None})
    return meetings


def _page_text(html: str) -> str:
    return html_to_text(between(html, 'id="article"', ('id="lastUpdate"', "<footer")))


PAGE_FOOTER = re.compile(r"^\s*Page \d+ of \d+\s*$")


def strip_running_lines(pages: list[str]) -> str:
    """Join PDF pages without their running header and "Page n of m" footer, which would
    otherwise sit in the middle of sentences (and break quote checks across pages). A
    running header is a line that starts at least half of the pages."""
    firsts = [p.strip().splitlines()[0].strip() for p in pages if p.strip()]
    common = {line for line in firsts if firsts.count(line) >= max(2, len(pages) // 2)}
    kept = [
        line for page in pages for line in page.splitlines()
        if line.strip() not in common and not PAGE_FOOTER.match(line)
    ]
    return "\n".join(kept)


def _pdf_text(body: bytes) -> str:
    from pypdf import PdfReader  # optional dependency: pip install '.[collect]'

    reader = PdfReader(io.BytesIO(body))
    return strip_running_lines([page.extract_text() or "" for page in reader.pages])


def collect(archive, http, *, meetings: int = 4, now: Callable[[], datetime] = lambda: datetime.now(UTC),
            log: Callable[[str], None] = print) -> dict[str, int]:
    """Collect the last `meetings` FOMC meetings (statement, press conference, minutes)."""
    seen = archive.seen("fed")
    counts = {"documents": 0, "skipped": 0}
    calendar = parse_calendar(http.get(CALENDAR).decode("utf-8", "replace"))
    past = [m for m in calendar if _eastern(m["decision"], 14) <= now()][:meetings]
    for meeting in past:
        stamp = meeting["decision"].strftime("%Y%m%d")
        event_id = f"fomc:{meeting['decision'].isoformat()}"
        parts = [
            ("statement", f"{FED}/newsevents/pressreleases/monetary{stamp}a.htm",
             _eastern(meeting["decision"], 14), True),
            ("presconf", f"{FED}/mediacenter/files/FOMCpresconf{stamp}.pdf",
             _eastern(meeting["decision"], 14, 30), True),
        ]
        if meeting["minutes_release"] and _eastern(meeting["minutes_release"], 14) <= now():
            parts.append(("minutes", f"{FED}/monetarypolicy/fomcminutes{stamp}.htm",
                          _eastern(meeting["minutes_release"], 14),
                          meeting["minutes_release_exact"]))
        for kind, url, published, exact in parts:
            source_id = f"{kind}:{stamp}"
            if source_id in seen:
                continue
            try:
                body = http.get(url)
            except Exception as exc:  # e.g. no press conference for this meeting
                counts["skipped"] += 1
                log(f"FOMC {stamp} {kind}: not available ({type(exc).__name__})")
                continue
            text = _pdf_text(body) if url.endswith(".pdf") else _page_text(
                body.decode("utf-8", "replace"))
            sections = split_sections(text)
            fetched_at = now()
            documents = [
                Document(
                    document_id=f"fed:{kind}:{stamp}" + (f":part-{n}" if len(sections) > 1 else ""),
                    text=section,
                    source=f"fomc-{kind}",
                    source_type="fed",
                    published_at=published,
                    observed_at=published,
                    symbols=["FED"],
                    event_ids=[event_id],
                    url=url,
                    collection="replay",
                )
                for n, section in enumerate(sections, start=1)
            ]
            if not documents:
                counts["skipped"] += 1
                continue
            events = [KnownEvent(event_id=event_id, symbol="FED", event_type="macro",
                                 available_at=_eastern(meeting["decision"], 14),
                                 source="fomc-calendar")] if kind == "statement" else []
            archive.write("fed", Batch(
                raw=[{"source_id": source_id, "url": url, "published_at": published.isoformat(),
                      "published_at_exact": exact, "fetched_at": fetched_at.isoformat(),
                      "sections": len(sections), "chars": len(text),
                      "sha256": hashlib.sha256(body).hexdigest()}],
                documents=documents, events=events, ids=[source_id],
            ), fetched_at)
            counts["documents"] += len(documents)
            log(f"FOMC {stamp} {kind}: {len(documents)} sections")
    return counts
