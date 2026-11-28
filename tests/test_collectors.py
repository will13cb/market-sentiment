"""Storage, windows, Fed, news, transcripts and forum collectors. Synthetic data, no network."""

import io
import json
from datetime import UTC, datetime

import pytest

from market_sentiment.collect import cli, fed, forum, news, transcripts, windows
from market_sentiment.collect.pull import pull_s3
from market_sentiment.collect.storage import Batch, LocalArchive, S3Archive
from market_sentiment.collect.text import split_sections
from market_sentiment.models import Document

NOW = datetime(2026, 11, 20, 12, tzinfo=UTC)


class FakeS3:
    """Enough of the S3 API for the archive: put (no overwrite), list (paged), get."""

    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def put_object(self, Bucket, Key, Body, IfNoneMatch=None):
        if IfNoneMatch == "*" and Key in self.objects:
            raise RuntimeError("PreconditionFailed")
        self.objects[Key] = Body

    def list_objects_v2(self, Bucket, Prefix, ContinuationToken=None):
        keys = sorted(k for k in self.objects if k.startswith(Prefix))
        start = int(ContinuationToken or 0)
        page = keys[start : start + 2]  # tiny pages, to exercise pagination
        more = start + 2 < len(keys)
        return {"Contents": [{"Key": k} for k in page], "IsTruncated": more,
                "NextContinuationToken": str(start + 2)}

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key])}


class FakeHttp:
    def __init__(self, pages: dict[str, bytes | Exception]):
        self.pages, self.calls = pages, []

    def get(self, url):
        self.calls.append(url)
        page = self.pages[url]
        if isinstance(page, Exception):
            raise page
        return page


def doc(i, **kw):
    return Document(document_id=f"d{i}", text=f"text {i}", source="s", source_type="news",
                    published_at=NOW, observed_at=NOW, symbols=["AAPL"], **kw)


# --- storage ---------------------------------------------------------------------------


def test_s3_archive_is_append_only_and_lists_seen_ids():
    s3 = FakeS3()
    archive = S3Archive("bucket", client=s3, run_id="20261120T120000Z")
    for i in range(3):
        archive.write("news", Batch(documents=[doc(i)], ids=[f"id{i}"]), NOW)
    assert archive.seen("news") == {"id0", "id1", "id2"}
    assert len([k for k in s3.objects if k.startswith("news/documents/")]) == 3
    with pytest.raises(RuntimeError, match="PreconditionFailed"):
        S3Archive("bucket", client=s3, run_id="20261120T120000Z").write(
            "news", Batch(documents=[doc(9)], ids=["x"]), NOW)  # same key: refused


def test_pull_dedupes_documents_by_id(tmp_path):
    s3 = FakeS3()
    archive = S3Archive("bucket", client=s3, run_id="r1")
    archive.write("news", Batch(documents=[doc(1)], ids=["a"]), NOW)
    S3Archive("bucket", client=s3, run_id="r2").write("news", Batch(documents=[doc(1), doc(2)],
                                                                     ids=["b"]), NOW)
    counts = pull_s3(S3Archive("bucket", client=s3), tmp_path)
    assert counts == {"news.documents": 2}
    rows = (tmp_path / "s3/news/documents.jsonl").read_text().splitlines()
    assert [json.loads(r)["document_id"] for r in rows] == ["d1", "d2"]


def test_licensed_text_is_refused_inside_the_repository(tmp_path):
    with pytest.raises(SystemExit, match="refusing"):
        cli._check_target("news", str(cli.REPO_ROOT / "archive"))
    cli._check_target("news", str(cli.REPO_ROOT / "data" / "archive"))  # git-ignored: allowed
    cli._check_target("news", str(tmp_path))
    cli._check_target("fed", str(cli.REPO_ROOT / "archive"))  # public domain: allowed


def test_split_sections_respects_the_limit():
    text = "\n\n".join(f"Paragraph {i} " + "word " * 300 for i in range(10))
    sections = split_sections(text, limit=2000)
    assert all(len(s) <= 2000 for s in sections) and len(sections) > 1
    assert "".join(s.replace("\n", "") for s in sections).count("Paragraph") == 10


# --- Fed and windows --------------------------------------------------------------------

CALENDAR = b"""
<a href="/newsevents/pressreleases/monetary20261028a.htm">Statement</a>
<a href="/monetarypolicy/fomcpresconf20261028.htm">Press Conference</a>
<a href="/newsevents/pressreleases/monetary20260916a.htm">Statement</a>
<a href="/monetarypolicy/fomcminutes20260916.htm">HTML</a> (Released October 7, 2026)
<a href="/newsevents/pressreleases/monetary20261209a.htm">Statement</a>
"""
STATEMENT = (b'<html><body><div id="nav">menu</div><div id="article"><p>Synthetic test '
             b'statement: the Committee decided to maintain the target range.</p></div>'
             b'<div id="lastUpdate">Last update</div></body></html>')
MINUTES = (b'<div id="article"><p>Synthetic minutes. Participants discussed inflation.</p>'
           b'</div>')


def test_calendar_parsing():
    meetings = fed.parse_calendar(CALENDAR.decode())
    assert [m["decision"].isoformat() for m in meetings] == [
        "2026-12-09", "2026-10-28", "2026-09-16"]
    sept = meetings[2]
    assert sept["minutes_release"].isoformat() == "2026-10-07" and sept["minutes_release_exact"]


def test_fed_collects_past_meetings_only(tmp_path, monkeypatch):
    monkeypatch.setattr(fed, "_pdf_text", lambda body: "Synthetic press conference text.")
    base = "https://www.federalreserve.gov"
    http = FakeHttp({
        fed.CALENDAR: CALENDAR,
        f"{base}/newsevents/pressreleases/monetary20261028a.htm": STATEMENT,
        f"{base}/mediacenter/files/FOMCpresconf20261028.pdf": b"%PDF",
        f"{base}/newsevents/pressreleases/monetary20260916a.htm": STATEMENT,
        f"{base}/mediacenter/files/FOMCpresconf20260916.pdf": RuntimeError("404"),
        f"{base}/monetarypolicy/fomcminutes20260916.htm": MINUTES,
    })
    archive = LocalArchive(tmp_path)
    counts = fed.collect(archive, http, meetings=4, now=lambda: NOW, log=lambda _: None)
    assert counts == {"documents": 4, "skipped": 1}  # Dec meeting is in the future
    docs = [json.loads(line) for line in (tmp_path / "documents/2026-11-20.jsonl").read_text()
            .splitlines()]
    statement = next(d for d in docs if d["document_id"] == "fed:statement:20261028")
    assert statement["symbols"] == ["FED"] and statement["source_type"] == "fed"
    assert statement["text"].startswith("Synthetic test statement") and "menu" not in statement["text"]
    assert statement["published_at"] == "2026-10-28T18:00:00Z"  # 14:00 EDT
    assert statement["collection"] == "replay"
    minutes = next(d for d in docs if d["document_id"] == "fed:minutes:20260916")
    assert minutes["published_at"] == "2026-10-07T18:00:00Z"
    # A second run fetches nothing new.
    again = fed.collect(archive, http, meetings=4, now=lambda: NOW, log=lambda _: None)
    assert again["documents"] == 0


def test_windows_from_earnings_filings_and_fomc():
    submissions = {"filings": {"recent": {
        "form": ["8-K", "8-K", "8-K", "8-K"],
        "items": ["2.02,9.01", "5.02", "2.02", "2.02"],
        "filingDate": ["2026-10-30", "2026-10-01", "2026-07-31", "2026-05-01"],
        "accessionNumber": ["a1", "a2", "a3", "a4"],
    }}}
    sec = FakeHttp({"https://data.sec.gov/submissions/CIK0000320193.json":
                    json.dumps(submissions).encode()})
    result = windows.build([{"ticker": "AAPL", "cik": 320193}], sec,
                           FakeHttp({fed.CALENDAR: CALENDAR}), seasons=2, meetings=4,
                           now=lambda: NOW)
    assert [w["event_date"] for w in result["earnings"]["AAPL"]] == ["2026-10-30", "2026-07-31"]
    assert result["earnings"]["AAPL"][0] | {} == {
        "event_date": "2026-10-30", "accession": "a1", "start": "2026-10-28", "end": "2026-11-04"}
    assert [m["decision_date"] for m in result["fomc"]] == ["2026-10-28", "2026-09-16"]
    ranges = windows.ticker_ranges(result)
    assert ranges["AAPL"][0][0] == datetime(2026, 10, 28, tzinfo=UTC)


# --- news ---------------------------------------------------------------------------------

def finnhub_item(i, related="AAPL", headline=None):
    return {"id": i, "datetime": int(datetime(2026, 10, 30, 21, i % 60, tzinfo=UTC).timestamp()),
            "headline": headline or f"Synthetic headline {i}", "related": related,
            "source": "Yahoo", "summary": f"Synthetic summary {i}.",
            "url": f"https://news.example/{i}", "image": "x"}


ARTICLE = ("<html><body><article><h1>Title</h1>" + "<p>Synthetic article sentence. </p>" * 60
           + "</article></body></html>").encode()


def test_pick_items_filters_dedupes_and_spreads():
    items = [finnhub_item(i) for i in range(10)] + [
        finnhub_item(50, related="MSFT"), finnhub_item(51, headline="Synthetic headline 3")]
    picked = news.pick_items(items, "AAPL", per_window=5)
    ids = [p["id"] for p in picked]
    assert len(ids) == 5 and 50 not in ids and 51 not in ids
    assert ids == sorted(ids) and ids[0] == 0 and ids[-1] >= 8  # spread, not the first five


def test_news_full_text_or_summary_fallback(tmp_path):
    items = [finnhub_item(1), finnhub_item(2)]
    start, end = datetime(2026, 10, 28, tzinfo=UTC), datetime(2026, 11, 4, tzinfo=UTC)
    api = FakeHttp({f"{news.FINNHUB}?symbol=AAPL&from=2026-10-28&to=2026-11-04":
                    json.dumps(items).encode()})
    web = FakeHttp({"https://news.example/1": ARTICLE,
                    "https://news.example/2": RuntimeError("403 paywall")})
    archive = LocalArchive(tmp_path)
    counts = news.collect({"AAPL": [(start, end)]}, archive, api, web, now=lambda: NOW,
                          log=lambda _: None)
    assert counts == {"articles": 2, "full_text": 1, "summary_only": 1}
    docs = {json.loads(line)["document_id"]: json.loads(line)
            for line in (tmp_path / "documents/2026-11-20.jsonl").read_text().splitlines()}
    full, summary = docs["finnhub:1"], docs["finnhub:2"]
    assert full.get("text_kind", "full") == "full" and full["text"].startswith("Synthetic headline 1")
    assert full["text"].count("Synthetic article sentence") >= 10
    assert summary["text_kind"] == "summary" and "Synthetic summary 2" in summary["text"]
    assert full["observed_at"] == full["published_at"] and full["collection"] == "replay"
    assert news.collect({"AAPL": [(start, end)]}, archive, api, web, now=lambda: NOW,
                        log=lambda _: None)["articles"] == 0


# --- transcripts and forum --------------------------------------------------------------------

TRANSCRIPT = """Apple (AAPL) Q4 2026 Earnings Call Transcript
Oct 30, 2026, 5:00 p.m. ET
Prepared Remarks:
Operator
Good afternoon and welcome. (Synthetic test transcript.)
Tim Cook -- Chief Executive Officer
We delivered record revenue this quarter.
Questions & Answers:
Analyst
Can you talk about margins next quarter?
Kevan Parekh -- Chief Financial Officer
We expect gross margin to be between 46 and 47 percent.
Call participants:
Operator
"""


def test_transcript_split_and_time():
    parts = transcripts.split_transcript(TRANSCRIPT)
    assert "record revenue" in parts["prepared"] and "margins next quarter" in parts["qa"]
    assert "Call participants" not in parts["qa"]
    assert transcripts.call_time(TRANSCRIPT, None) == datetime(2026, 10, 30, 21, tzinfo=UTC)
    docs = transcripts.documents_for("AAPL", TRANSCRIPT, None, datetime(2026, 10, 30, 21, tzinfo=UTC))
    assert [d.document_id for d in docs] == ["fool:AAPL:2026-10-30:prepared-1",
                                             "fool:AAPL:2026-10-30:qa-1"]
    assert all(d.source_type == "transcript" and d.event_ids == ["call:AAPL:2026-10-30"]
               for d in docs)


def test_transcript_fetch_failure_and_import_dir(tmp_path):
    rows = transcripts.parse_list("AAPL https://fool.example/a 2026-10-30\n# comment\n")
    web = FakeHttp({"https://fool.example/a": RuntimeError("403")})
    archive = LocalArchive(tmp_path / "archive")
    counts = transcripts.collect(rows, archive, web, sleep=lambda _: None, log=lambda _: None)
    assert counts["failed"] == 1
    pasted = tmp_path / "pasted"
    pasted.mkdir()
    (pasted / "AAPL_2026-10-30.txt").write_text(TRANSCRIPT)
    assert transcripts.import_dir(pasted, archive, log=lambda _: None) == {
        "transcripts": 1, "documents": 2}
    assert transcripts.import_dir(pasted, archive, log=lambda _: None)["transcripts"] == 0


def test_forum_posts(tmp_path):
    start, end = datetime(2026, 10, 28, tzinfo=UTC), datetime(2026, 11, 4, tzinfo=UTC)
    post = {"id": "p1", "title": "AAPL guidance thoughts", "selftext": "Synthetic post.",
            "created_utc": int(datetime(2026, 10, 31, tzinfo=UTC).timestamp()), "score": 42,
            "num_comments": 3, "permalink": "/r/stocks/comments/p1/"}
    removed = post | {"id": "p2", "title": "AAPL", "selftext": "[removed]", "score": 1}
    pages = {}
    for sub in forum.SUBREDDITS:
        url = (f"{forum.ARCTIC_SHIFT}?subreddit={sub}&query=AAPL&limit=100"
               f"&after=2026-10-28&before=2026-11-04")
        pages[url] = json.dumps({"data": [post, removed] if sub == "stocks" else []}).encode()
    counts = forum.collect({"AAPL": [(start, end)]}, LocalArchive(tmp_path), FakeHttp(pages),
                           now=lambda: NOW, log=lambda _: None)
    assert counts == {"posts": 2}
    docs = [json.loads(x) for x in (tmp_path / "documents/2026-11-20.jsonl").read_text().splitlines()]
    assert docs[0]["source_type"] == "social" and docs[0]["engagement"] == 42


# --- fixes found against the real corpus ---------------------------------------------------

FOOL_PAGE = """Search for a company
Top 10 Stocks to Buy Now
CALL PARTICIPANTS
Jane Doe — Chief Executive Officer
TAKEAWAYS
Revenue grew. (The site's own summary, not the call.)
Full Conference Call Transcript
Jane Doe: Good afternoon. We had a strong quarter. (Synthetic.)
Jane Doe: We'll take your questions after these remarks.
Operator: Our first question is from A. Analyst of Example Bank.
A. Analyst: How are margins?
Jane Doe: Stable.
Operator: This concludes today's call.
Read Next
Nov 27, 2026 •By Someone
An unrelated article title
This article is a transcript of this conference call produced for The Motley Fool.
"""


def test_fool_page_keeps_only_the_call_and_splits_at_the_first_question():
    parts = transcripts.split_transcript(FOOL_PAGE)
    assert parts["prepared"].startswith("Jane Doe: Good afternoon")
    assert "TAKEAWAYS" not in parts["prepared"] and "Search for" not in parts["prepared"]
    assert "take your questions" in parts["prepared"]  # announcing Q&A is still prepared
    assert parts["qa"].startswith("Operator: Our first question")
    assert parts["qa"].endswith("This concludes today's call.")  # "Read Next" cut off


def test_qa_handed_over_by_investor_relations():
    page = ("Full Conference Call Transcript\nIR Head: Welcome. CEO remarks follow.\n"
            "CEO: Great quarter.\nIR Head: Now we're going to go to questions from investors.\n"
            "CEO: Answer.\nRead Next\n")
    parts = transcripts.split_transcript(page)
    assert parts["prepared"].endswith("CEO: Great quarter.")
    assert parts["qa"].startswith("IR Head: Now we're going to go to questions")


def test_retired_runs_are_skipped_by_seen_and_pull(tmp_path):
    s3 = FakeS3()
    S3Archive("b", client=s3, run_id="old").write("transcripts", Batch(documents=[doc(1)],
                                                                       ids=["url1"]), NOW)
    assert S3Archive("b", client=s3).seen("transcripts") == {"url1"}
    S3Archive("b", client=s3, run_id="fix").retire("transcripts", ["old"], "parser fool-2")
    archive = S3Archive("b", client=s3, run_id="new")
    assert archive.seen("transcripts") == set()  # so the page is fetched again
    archive.write("transcripts", Batch(documents=[doc(2)], ids=["url1"]), NOW)
    pull_s3(S3Archive("b", client=s3), tmp_path)
    rows = (tmp_path / "s3/transcripts/documents.jsonl").read_text().splitlines()
    assert [json.loads(r)["document_id"] for r in rows] == ["d2"]
    assert "old" in s3.objects["transcripts/retired/fix.txt"].decode()  # reason kept


def test_windows_latest_results_per_quarter_and_overrides():
    submissions = {"filings": {"recent": {
        "form": ["8-K", "8-K", "8-K"],
        "items": ["2.02", "2.02,9.01", "2.02"],
        "filingDate": ["2026-10-21", "2026-10-02", "2026-07-22"],  # deliveries on Oct 2
        "accessionNumber": ["q3", "deliveries", "q2"],
    }}}
    def eight_ks(rows):
        return json.dumps({"filings": {"recent": {
            "form": ["8-K"] * len(rows), "items": ["2.02"] * len(rows),
            "filingDate": [r[0] for r in rows], "accessionNumber": [r[1] for r in rows]}}}).encode()

    sec = FakeHttp({
        "https://data.sec.gov/submissions/CIK0001318605.json": json.dumps(submissions).encode(),
        # re-registered issuer: new CIK has the recent results, the old one the earlier ones
        "https://data.sec.gov/submissions/CIK0002115436.json": eight_ks([("2026-10-30", "new-q3"),
                                                                         ("2026-07-31", "new-q2")]),
        "https://data.sec.gov/submissions/CIK0000034088.json": eight_ks([("2026-05-01", "old-q1")]),
    })
    universe = [{"ticker": "TSLA", "cik": 1318605},
                {"ticker": "XOM", "cik": 2115436, "former_ciks": [34088]},
                {"ticker": "ZZZ", "cik": 1, "earnings_dates": ["2026-05-01", "2026-10-30"]}]
    result = windows.build(universe, sec, FakeHttp({fed.CALENDAR: CALENDAR}), now=lambda: NOW)
    assert [w["accession"] for w in result["earnings"]["TSLA"]] == ["q3", "q2"]
    assert [w["accession"] for w in result["earnings"]["XOM"]] == ["new-q3", "new-q2"]
    assert [w["event_date"] for w in result["earnings"]["ZZZ"]] == ["2026-10-30", "2026-05-01"]
    assert "CIK0000000001" not in " ".join(sec.calls)  # override: EDGAR not consulted


def test_transcripts_from_the_bucket_inbox_are_imported_once_with_their_source():
    s3 = FakeS3()
    s3.objects["inbox/transcripts/"] = b""  # the console's folder marker
    s3.objects["inbox/transcripts/XOM_2026-07-31.txt"] = (
        "Jul 31, 2026, 10:30 a.m. ET\n\nCEO: Good morning. (Synthetic.)\n\n"
        "Questions and Answers\n\nOperator: Our first question.\nCEO: Answer.\n").encode()
    s3.objects["inbox/transcripts/notes.txt"] = b"not a transcript name"
    archive = S3Archive("b", client=s3, run_id="imp")
    assert transcripts.import_inbox(archive, log=lambda _: None) == {"transcripts": 1,
                                                                     "documents": 2}
    docs = [json.loads(x) for x in s3.objects["transcripts/documents/imp-0001.jsonl"].decode()
            .splitlines()]
    assert {d["source"] for d in docs} == {"company-ir"}
    assert [d["document_id"].rsplit(":", 1)[1] for d in docs] == ["prepared-1", "qa-1"]
    assert docs[0]["published_at"] == "2026-07-31T14:30:00Z"
    again = S3Archive("b", client=s3, run_id="imp2")
    assert transcripts.import_inbox(again, log=lambda _: None)["transcripts"] == 0
    assert docs[0]["document_id"] == "company-ir:XOM:2026-07-31:prepared-1"


# --- news text cleaning ----------------------------------------------------------------

def test_teaser_stub_becomes_headline_and_summary():
    from market_sentiment.collect.clean import article_text
    body = ("Stock Market Today: Something Else Entirely (Live Coverage) · A Daily "
            "Jane Roe August 3, 2026 7 min read AAPL MSFT Teaser sentence. "
            "Continue Reading Terms and Privacy Policy Your Privacy Choices More Info")
    text, kind = article_text("Synthetic headline about AAPL", "Synthetic summary.", body)
    assert kind == "summary" and text == "Synthetic headline about AAPL\n\nSynthetic summary."


def test_boilerplate_lines_are_removed_and_the_article_kept():
    from market_sentiment.collect.clean import article_text
    paragraph = "Synthetic article sentence about Apple's quarter. " * 12
    body = "\n".join(["Synthetic headline", "This post may contain links from our sponsors and "
                      "affiliates, and X may receive compensation.", paragraph,
                      "Contact [email protected] for any questions or corrections."])
    text, kind = article_text("Synthetic headline", "s", body)
    assert kind == "full" and text == f"Synthetic headline\n\n{paragraph.strip()}"


def test_reclean_rewrites_stored_news_as_a_new_run_and_retires_the_old():
    s3 = FakeS3()
    item = {"id": 7, "headline": "Synthetic headline", "summary": "Synthetic summary.",
            "url": "https://news.example/7", "datetime": 1793803063, "source": "Yahoo"}
    stub = Document(document_id="finnhub:7", source="yahoo", source_type="news",
                    text="Synthetic headline\n\nOther article teaser. Continue Reading",
                    published_at=NOW, observed_at=NOW, symbols=["AAPL"], collection="replay")
    S3Archive("b", client=s3, run_id="old").write(
        "news", Batch(raw=[{"source_id": "finnhub:7", "finnhub": item}], documents=[stub],
                      ids=["finnhub:7"]), NOW)
    counts = news.reclean(S3Archive("b", client=s3, run_id="clean"), log=lambda _: None)
    assert counts == {"documents": 1, "changed": 1, "now_summary": 1, "runs_retired": 1}
    reader = S3Archive("b", client=s3)
    assert reader.retired("news") == {"old"} and reader.seen("news") == {"finnhub:7"}
    [line] = reader.read_lines("documents")["news"]
    doc = json.loads(line)
    assert doc["text"] == "Synthetic headline\n\nSynthetic summary." and doc["text_kind"] == "summary"
    assert "news/documents/old-0001.jsonl" in s3.objects  # kept for audit


def test_pdf_running_header_and_page_footer_are_removed():
    header = "September 16, 2026 Chair's Press Conference FINAL"
    pages = [f"{header}\nPage {i} of 3\nSynthetic sentence {i} continues" for i in (1, 2, 3)]
    text = fed.strip_running_lines(pages)
    assert header not in text and "Page" not in text
    assert text == "Synthetic sentence 1 continues\nSynthetic sentence 2 continues\n" \
                   "Synthetic sentence 3 continues"
