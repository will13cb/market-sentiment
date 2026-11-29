# Where the data comes from

The proof-of-concept corpus: what each source is, how it is fetched, where it is stored,
and how its timestamps are set. The goal of this corpus is to **demonstrate the agent
system on real text**, not to find alpha, so it is deliberately small: the 10 stocks in
`config/universe.json`, their last two earnings seasons, and the last 4 FOMC meetings.
For the wider landscape of sources (paid vendors, other news APIs), see
[data-sources.md](data-sources.md).

## The sources

| Source type | Source | What you get | Cost / limits | Stored in | Collector |
| --- | --- | --- | --- | --- | --- |
| `filing` | SEC EDGAR 8-K + Exhibit 99.1 | Official press releases, reliable "Accepted" timestamps | Free; ≤ 10 requests/s, User-Agent with contact required | public `archive` branch | `edgar` |
| `fed` | federalreserve.gov: FOMC statement, press-conference transcript (PDF), minutes | Official macro text | Free | public `archive` branch | `fed` |
| `news` | Finnhub `/company-news`, then the article page itself | Headline, summary, URL, timestamp per ticker and date range, **plus the full article text** | Free key; 60 calls/min, about 1,000/day | private S3 bucket | `news` |
| `transcript` | Motley Fool earnings-call transcripts | Prepared remarks + Q&A | Free to read; a few saved privately, never republished | private S3 bucket | `transcripts` |
| `social` (optional) | Arctic Shift slice of r/stocks and r/wallstreetbets for the same windows | Retail posts for the divergence lens | Free, community-run; deleted posts are missing | private S3 bucket | `forum` |

US federal works (SEC filings, Federal Reserve releases) are public domain, so they are
kept in the public repository's `archive` branch. Everything else is someone else's
copyrighted text: it goes only to the **private S3 bucket `amzn-s3-ns-bucket7`** (us-east-1,
public access blocked) and is never committed. The collector refuses to write licensed text
to any path inside the repository except the git-ignored `data/` folder
([ADR 0016](decisions/0016-replay-data-and-storage-split.md)).

```mermaid
flowchart LR
  subgraph public["Public domain"]
    SEC["SEC EDGAR<br/>8-K + EX-99"]
    FED["federalreserve.gov<br/>statement, presser, minutes"]
  end
  subgraph licensed["Licensed text"]
    FH["Finnhub company-news<br/>+ article pages"]
    MF["Motley Fool<br/>transcripts"]
    AS["Arctic Shift<br/>Reddit posts"]
  end
  SEC --> AB[("archive branch<br/>(public git)")]
  FED --> AB
  FH --> S3[("S3 amzn-s3-ns-bucket7<br/>(private, append-only)")]
  MF --> S3
  AS --> S3
  AB --> PULL["market-sentiment-archive pull<br/>→ data/archive/ (git-ignored)"]
  S3 --> PULL
  PULL --> SCORE["market-sentiment<br/>(agents, Bedrock)"]
```

## Ingestion is separate from scoring

Collectors only fetch and store. They make no LLM calls and cost nothing, and the scoring
pipeline never fetches anything. So you can collect news (or any source) whenever you want
without running the pipeline, and score later from what is archived:

```bash
market-sentiment-collect news --windows archive/windows.json            # ingest only
market-sentiment-archive pull --out data/archive                         # later: bring it here
market-sentiment --input data/archive/*/*/documents*.jsonl --events data/archive/*/*/events*.jsonl ...
```

In GitHub Actions, the `collect` workflow runs **one collector per dispatch** (choose the
source in the Run workflow form; optional ticker filter and items per window). The
scheduled `collect-edgar` workflow keeps collecting live filings every 2 hours on weekdays.

## Each source in detail

### Windows (`market-sentiment-collect windows`)

Derived, not fetched text. For each stock, the last `--seasons` (2) earnings 8-Ks
(Item 2.02) from EDGAR give an **earnings window from 2 days before to 5 days after** the
filing date. Two rules keep these the actual results releases:

- **One per calendar quarter, the latest.** Tesla also files its deliveries numbers under
  Item 2.02 (Oct 2 before the Oct 21 results), and these would otherwise push out the
  previous quarter's results.
- **Every CIK of the company.** ExxonMobil files as ExxonMobil Holdings Corp. since 2026,
  so `config/universe.json` lists the new CIK with the old one in `former_ciks`. A company
  can also list `earnings_dates` as a transparent manual override. The Fed calendar page gives the last `--meetings` (4) FOMC decision dates,
with a window from 1 day before to 2 days after. Written to `archive/windows.json` so every
later collector reads the same windows.

### SEC EDGAR (`edgar`, `edgar --windows`)

- Live mode (scheduled): new 8-Ks from the last `--lookback-days`. `observed_at` is the
  fetch time, so these are `collection: "live"`.
- Backfill mode (`--windows archive/windows.json`): the 8-Ks inside the earnings windows,
  stored as `collection: "replay"`.
- `published_at` is EDGAR's "Accepted" time from the filing index page (Eastern → UTC).
  Details: [design.md section 9](design.md#9-real-data-collection).
- **Inline-XBRL documents.** Index pages link them through the browser viewer
  (`/ix?doc=/Archives/...`), whose page holds only "Please enable JavaScript to use the
  EDGAR Inline XBRL Viewer". Until 2026-11-29 the collector stored that page: 28 of 66
  filings, found by the label check ([label-check.md](label-check.md)). The collector now
  follows the `doc` path and rejects the placeholder. `edgar-refetch` re-downloads the
  archived placeholders and appends corrected copies under the same IDs (append-only);
  readers keep the last copy of an ID (`models.latest_documents`).

### Federal Reserve (`fed`)

Per meeting, three documents with symbol `FED` and event `fomc:<date>`:

| Document | URL pattern | `published_at` |
| --- | --- | --- |
| Statement | `/newsevents/pressreleases/monetary<YYYYMMDD>a.htm` | 14:00 ET on decision day |
| Press conference transcript | `/mediacenter/files/FOMCpresconf<YYYYMMDD>.pdf` (text via pypdf) | 14:30 ET (the start of the conference; the transcript itself is posted later) |
| Minutes | linked from the calendar | 14:00 ET on the release day (about 3 weeks later) |

Long texts are split into numbered sections (`fed:minutes:<date>:part-2`) so each fits what
an agent reads. A missing PDF is skipped and logged, not fatal.

### Finnhub news (`news`)

1. `GET /api/v1/company-news?symbol=<T>&from=<start>&to=<end>` per stock and window, at most
   one call per 1.1 seconds (under the 60/min limit). The key is the `FINNHUB_API_KEY`
   secret, sent as a header.
2. Keep items whose `related` field includes the ticker, drop repeated IDs and headlines,
   and pick up to `--per-window` (15) spread evenly across the window.
3. Fetch each article URL and extract the main text with trafilatura. When that fails
   (paywall, JavaScript-only page, too short), store headline + Finnhub summary and mark
   the document `text_kind: "summary"` instead of `"full"`.

Document ID `finnhub:<id>`; `source` is Finnhub's publisher name.

Finnhub's `related` field tags every ticker a story mentions, so market roundups ("Top Dow
movers") and peer stories (Valero, Chevron under XOM) come through. They are not filtered at
ingestion on purpose: deciding what a document is about is an agent's job (the relevance
specialist), and the share of such documents is itself a measure of how noisy the vendor's
tagging is. First corpus: 168 of 299 articles with full text, 131 headline + summary.

**Cleaning before anything reads it** (`collect/clean.py`, `clean-1`). Agents read the
stored text, so it has to be the article and nothing else. Extraction keeps page furniture,
and some "articles" are teasers for another page. The cleaner removes boilerplate lines
(sponsor disclosures, "Contact … for corrections", privacy and sign-in links, bylines with
"min read", the repeated headline) and treats teaser and paywall stubs ("Continue
Reading", "Keep reading this article with Yahoo Finance Plus") as headline + Finnhub
summary, `text_kind: "summary"`. On the first corpus it turned 28 stubs into summaries
and removed boilerplate from 114 articles. Stored news is re-cleaned without refetching
by `news-reclean`, which writes a new run from the stored text and Finnhub items and
retires the old runs. Whether a clean article is really about the stock is not the
cleaner's job: the relevance agent labels roundups and peer stories.

**Vendor index for attention.** `news --index-only` re-queries Finnhub for each window and
stores only each item's ID and time (`news/vendor_index/`), no text and no page fetches.
Snapshots then count the vendor's full list (`news_available_count`) instead of the capped
sample of 15 per window that was collected for reading.

**Summary-only articles: kept, not re-ingested.** In the first corpus (2026-11-28), 131 of
299 articles (44%) could only be stored as headline + Finnhub summary:

| Publisher | Summary only | Why |
| --- | --- | --- |
| Benzinga | 50 of 50 | Mostly one-line items ("Maintains Overweight, raises price target"); the summary is often the whole story |
| Seeking Alpha | 25 of 25 | Paywalled. Getting around the paywall isn't legitimate. |
| Yahoo | 43 of 198 | Pages that load their text with scripts or show a consent screen |
| CNBC, Chartmill, Finnhub | 13 | Similar |

Re-running the collector wouldn't change this: it skips articles already collected, and the
same pages would fail the same way. Headline + summary still carries the event and often
the numbers, so these documents are kept for **event detection and relevance only**; they
are never scored for tone or framing (ADR 0020). Every such document is marked
`text_kind: "summary"`, so results can be reported with and without them, and the 44% rate
is itself a finding about free news data. If more full text is wanted later, the realistic
gain is the 43 Yahoo pages (a browser-based fetch and a retry mode for just those
articles), decided after the first scored run shows whether summaries hurt the labels.

### Earnings-call transcripts (`transcripts`)

- `config/transcripts.txt` lists about 20 pages (`TICKER URL [YYYY-MM-DD]`). Each is
  fetched **once**, at least 10 seconds apart.
- If a page can't be fetched, paste its text into files named `TICKER_YYYY-MM-DD.txt` in a
  folder outside the repository and run `transcripts --from-dir <folder>`, or upload them
  to the bucket's `inbox/transcripts/` folder and run Actions → collect →
  `transcripts-inbox`. Inbox imports are recorded with `source: "company-ir"` and IDs like
  `company-ir:XOM:2026-07-31:qa-3`; the inbox files themselves stay untouched.
- **Imported from company investor-relations sites so far:** GOOGL 2026-07-22 (Q2, not on
  fool.com) and XOM 2026-07-31 (Q2, a scanned PDF: OCR'd, OCR errors and page footers
  fixed, a "Questions and Answers" line added before the operator opens Q&A). XOM's note
  that earnings answers refer to adjusted earnings is kept, because it changes how the
  numbers read.
- Each transcript is split into prepared remarks and Q&A, then into sections
  (`fool:AAPL:2026-10-30:qa-2`), all sharing the event `call:<ticker>:<date>`.
- `published_at` is the call time printed on the page (for example "5:00 p.m. ET"), or
  17:00 ET on the given date when the page has none. The page's own date wins over the
  date in the list.
- **Only the call is kept.** Fool pages carry site navigation, an editorial summary
  ("Takeaways", "Risks", a glossary, partly written by an LLM) and "Read Next" links. The
  collector keeps the text between "Full Conference Call Transcript" and "Read Next" or the
  closing disclaimer, so the agents read management's and analysts' words, not the site's
  summary of them. Q&A starts at the operator's first-question line, or where investor
  relations hands over to questions (Tesla). Parser version: `fool-2`.

### Reddit via Arctic Shift (`forum`, optional)

Posts in r/stocks and r/wallstreetbets inside each earnings window that mention the
ticker, top `--per-window` (10) by score. `engagement` is the score as archived. Deleted and
removed posts are missing, so this is a biased sample of what retail investors said.

## Timestamps: live vs replay

| | `published_at` | `observed_at` | `collection` |
| --- | --- | --- | --- |
| Live EDGAR collection | EDGAR "Accepted" time | when the collector fetched it | `live` |
| Everything fetched now for past windows | the source's own time | **= `published_at`** | `replay` |

Documents fetched today about last quarter have no honest first-seen time. Rather than
invent one silently, they are marked `replay` and their `observed_at` equals
`published_at`. Every snapshot reports `replay_share`. **A snapshot built from replay data
demonstrates the system; it is not evidence for a backtest.**

## S3 layout and access

```
amzn-s3-ns-bucket7/
  news/raw/<run>-0001.jsonl          provenance per fetch (URL, status, sha256)
  news/documents/<run>-0001.jsonl    documents in the input contract
  news/events/<run>-0001.jsonl       known events (when the source has them)
  news/index/<run>-0001.txt          IDs already collected (for deduplication)
  transcripts/...  forum/...         same layout
```

Every object is written once with `If-None-Match: *`, so a run can never overwrite an
earlier one; "already collected" comes from listing the `index/` prefix.

**Fixing a bad run without deleting anything:** `market-sentiment-collect retire
--retire-source transcripts --runs 20261128T181240Z --reason "..."` writes a marker under
`<source>/retired/`. `pull` and "already collected" then skip that run, so the next
collector run fetches the pages again with the fixed parser. The old objects stay, with
the reason, for audit. In Actions: collect → source `retire`.

**Known corrections so far:**

| Source | Retired run | Reason |
| --- | --- | --- |
| transcripts | `20261128T181240Z` | parser `fool-1` kept site navigation and Fool's editorial summary, and found no Q&A split |

Documents collected for the wrong TSLA and XOM windows before the windows fix stay in the
news archive; scoring reads `windows.json`, so they are simply outside every window.

| Who | Key | Permissions | Where it lives |
| --- | --- | --- | --- |
| GitHub Actions (collectors) | `ms-archive-writer` | put, get, list on the bucket | repository secrets `AWS_ARCHIVE_ACCESS_KEY_ID`, `AWS_ARCHIVE_SECRET_ACCESS_KEY`; variable `ARCHIVE_BUCKET` |
| Scoring session (`archive pull`) | `ms-archive-reader` | get, list only | environment variables `ARCHIVE_AWS_ACCESS_KEY_ID`, `ARCHIVE_AWS_SECRET_ACCESS_KEY`, `ARCHIVE_BUCKET` (optional `ARCHIVE_REGION`, default us-east-1) |

These are separate from the `AWS_*` variables used for Bedrock.

## Terms

Check each provider's terms before depending on it. In this project: SEC and Fed text is
public domain; Finnhub's free tier is used within its rate limits; article and transcript
text is stored privately for research and never republished; Reddit content comes from a
community archive and stays private.
