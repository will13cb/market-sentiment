"""EDGAR collector, against recorded (synthetic) fixtures. No network."""

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from market_sentiment.collect.edgar import (
    Http,
    _event_type,
    collect,
    html_to_text,
    parse_filing_index,
    trim_to_items,
)
from market_sentiment.collect.storage import LocalArchive
from market_sentiment.models import Document, KnownEvent

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures" / "edgar"
FOLDER = "https://www.sec.gov/Archives/edgar/data/320193/000032019326000105"
URLS = {
    "https://data.sec.gov/submissions/CIK0000320193.json": "CIK0000320193.json",
    f"{FOLDER}/0000320193-26-000105-index.htm": "0000320193-26-000105-index.htm",
    f"{FOLDER}/aapl-20261030.htm": "aapl-20261030.htm",
    f"{FOLDER}/a8-kex991.htm": "a8-kex991.htm",
}
NOW = datetime(2026, 11, 2, 14, 0, tzinfo=UTC)
APPLE = [{"ticker": "AAPL", "cik": 320193}]


class FakeHttp:
    def __init__(self):
        self.calls = []

    def get(self, url):
        self.calls.append(url)
        return (FIXTURES / URLS[url]).read_bytes()  # KeyError = an unexpected fetch


def run(tmp_path, http=None):
    archive = LocalArchive(tmp_path / "archive")
    http = http or FakeHttp()
    counts = collect(APPLE, archive, http, lookback_days=7, now=lambda: NOW, log=lambda _: None)
    return counts, archive, http


def lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_collects_documents_events_and_provenance(tmp_path):
    counts, archive, http = run(tmp_path)
    assert counts == {"filings": 1, "documents": 2, "skipped": 0}
    # The 10-Q and the 8-K outside the lookback are never fetched; the image is skipped.
    assert not any("logo.jpg" in u or "000032019326000050" in u for u in http.calls)
    docs = [Document.model_validate(d) for d in lines(archive.root / "documents/2026-11-02.jsonl")]
    main, exhibit = docs
    assert main.document_id == "sec:0000320193-26-000105"
    assert exhibit.document_id == "sec:0000320193-26-000105:ex-99-1"
    assert main.text.startswith("Item 2.02") and "hidden XBRL" not in main.text
    assert "Check the appropriate box" not in main.text  # cover page trimmed
    assert "var x" not in exhibit.text and "$98.1 billion" in exhibit.text
    # 16:30:09 Eastern on 2026-10-30 is EDT (UTC-4): 20:30:09 UTC.
    assert main.published_at == datetime(2026, 10, 30, 20, 30, 9, tzinfo=UTC)
    assert main.observed_at == NOW and main.source_type == "filing"
    assert main.event_ids == exhibit.event_ids == ["sec:0000320193-26-000105"]
    event = KnownEvent.model_validate(lines(archive.root / "events/2026-11-02.jsonl")[0])
    assert event.event_type == "earnings" and event.symbol == "AAPL"
    raw = lines(archive.root / "raw/edgar/2026-11-02.jsonl")[0]
    assert raw["submissions_acceptance_datetime"] == "2026-10-30T16:30:09.000Z"
    assert raw["accepted_at"] == "2026-10-30T20:30:09+00:00"
    assert all(len(d["sha256"]) == 64 for d in raw["documents"])


def test_second_run_adds_nothing_and_never_rewrites(tmp_path):
    _, archive, _ = run(tmp_path)
    before = {p: p.read_bytes() for p in archive.root.rglob("*") if p.is_file()}
    counts, _, http = run(tmp_path)
    assert counts["filings"] == 0
    assert http.calls == ["https://data.sec.gov/submissions/CIK0000320193.json"]
    after = {p: p.read_bytes() for p in archive.root.rglob("*") if p.is_file()}
    assert after == before


def test_existing_lines_are_kept_when_appending(tmp_path):
    archive = LocalArchive(tmp_path / "archive")
    (archive.root / "documents").mkdir(parents=True)
    (archive.root / "documents/2026-11-02.jsonl").write_text('{"earlier": true}\n')
    run(tmp_path)
    text = (archive.root / "documents/2026-11-02.jsonl").read_text()
    assert text.startswith('{"earlier": true}\n') and text.count("\n") == 3


def test_html_and_index_parsing():
    text = html_to_text('<div style="display:none">hidden</div><p>A&nbsp;b</p><p>c</p>')
    assert text == "A b\nc"
    assert trim_to_items("cover page\nItem 7.01 Regulation FD").startswith("Item 7.01")
    assert trim_to_items("no items here") == "no items here"
    index = parse_filing_index((FIXTURES / "0000320193-26-000105-index.htm").read_text())
    assert [d["type"] for d in index.documents] == ["8-K", "EX-99.1", "GRAPHIC"]
    winter = parse_filing_index("<p>Accepted</p><p>2026-12-01 16:05:00</p>")
    assert winter.accepted_at == datetime(2026, 12, 1, 21, 5, tzinfo=UTC)  # EST, UTC-5
    with pytest.raises(ValueError, match="Accepted"):
        parse_filing_index("<p>no timestamp</p>")


def test_item_mapping():
    assert _event_type("2.02,9.01") == "earnings"
    assert _event_type("2.01") == "m_and_a"
    assert _event_type("1.01,9.01") == "other"  # often a credit agreement
    assert _event_type("") == "other"


def test_user_agent_must_include_contact():
    with pytest.raises(ValueError, match="contact"):
        Http("market-sentiment")
    Http("market-sentiment research ops@example.com")


def test_cli_refuses_without_user_agent(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "SEC_USER_AGENT"}
    proc = subprocess.run(
        [sys.executable, "-m", "market_sentiment.collect.cli", "edgar",
         "--archive-dir", str(tmp_path)],
        capture_output=True, text=True, env=env,
    )
    assert proc.returncode == 2 and "SEC_USER_AGENT" in proc.stderr


def test_universe_config():
    companies = json.loads((ROOT / "config/universe.json").read_text())["companies"]
    assert len(companies) == 10
    assert len({c["ticker"] for c in companies}) == len({c["cik"] for c in companies}) == 10


def test_inline_xbrl_viewer_links_resolve_to_the_document_itself():
    from market_sentiment.collect.edgar import _absolute, is_placeholder
    assert _absolute("/ix?doc=/Archives/edgar/data/1/0001/a.htm") == \
        "https://www.sec.gov/Archives/edgar/data/1/0001/a.htm"
    assert _absolute("/Archives/edgar/data/1/0001/a.htm").endswith("/0001/a.htm")
    assert is_placeholder("Please enable JavaScript to use the EDGAR Inline XBRL Viewer.")
    assert not is_placeholder("Item 2.02 Results of Operations. " * 40)


def test_refetch_replaces_placeholders_append_only(tmp_path):
    from market_sentiment.collect.edgar import refetch_placeholders
    from market_sentiment.models import latest_documents
    archive = LocalArchive(tmp_path / "archive")
    stub = Document(document_id="sec:0001-26-000001", text="Please enable JavaScript to use "
                    "the EDGAR Inline XBRL Viewer.", source="sec-8k", source_type="filing",
                    published_at=NOW, observed_at=NOW, symbols=["AAPL"],
                    url="https://www.sec.gov/ix?doc=/Archives/edgar/data/1/0001/a.htm")
    good = stub.model_copy(update={"document_id": "sec:0001-26-000002", "text": "Item 8.01 x"})
    first = archive.root / "documents" / "2026-11-28.jsonl"
    first.parent.mkdir(parents=True)
    first.write_text("".join(d.model_dump_json() + "\n" for d in (stub, good)))
    before = first.read_text()

    class Pages:
        calls = []

        def get(self, url):
            self.calls.append(url)
            return (b"<html><body><p>Item 2.02 Results of Operations and Financial "
                    b"Condition.</p><p>Revenue was $1.0 billion.</p></body></html>")

    http = Pages()
    later = datetime(2026, 11, 29, 9, tzinfo=UTC)  # a refetch comes after the first copy
    counts = refetch_placeholders(archive, http, now=lambda: later, log=lambda _: None)
    assert counts == {"placeholders": 1, "fixed": 1, "still_unreadable": 0}
    assert http.calls == ["https://www.sec.gov/Archives/edgar/data/1/0001/a.htm"]
    assert first.read_text() == before  # nothing rewritten
    records = [json.loads(x) for p in sorted((archive.root / "documents").glob("*.jsonl"))
               for x in p.read_text().splitlines()]
    latest = {r["document_id"]: r for r in latest_documents(records)}
    assert len(records) == 3 and len(latest) == 2
    assert "Revenue was $1.0 billion" in latest[stub.document_id]["text"]
    assert latest[stub.document_id]["published_at"].startswith("2026-11-02T14:00")
    raw = lines(archive.root / "raw/edgar/2026-11-29.jsonl")[0]
    assert raw["refetch_of"] == stub.document_id and "placeholder" in raw["reason"]
    assert refetch_placeholders(archive, http, now=lambda: later, log=lambda _: None) == \
        {"placeholders": 0, "fixed": 0, "still_unreadable": 0}  # idempotent
