# Inputs to stock market sentiment

"Market sentiment" for one stock is the tone of what is being said about the company:
by the company itself, journalists, analysts, regulators and investors. This page
explains the kinds of input that carry that tone, how each one maps onto this
pipeline's document contract, and the timing problems each one brings.

The pipeline currently scores **text only**. Market-implied signals, such as options or
short interest, are listed at the end as separate candidate features. They are not
inputs to the scorer.

## 1. The document contract, field by field

Each input line is one JSON object (see the main [README](../README.md#input-contract)).
For stocks:

| Field | Meaning | Stock-specific guidance |
| --- | --- | --- |
| `document_id` | Stable, source-qualified ID | Use the source's own ID: `sec:0000320193-26-000105` (EDGAR accession number), `benzinga:12345678`. Never a row number. |
| `text` | The words that get scored | Headline plus body when licensing allows. A headline alone is short but often most of the signal. For long filings, use the relevant section (see 2.2). |
| `source` | Who published it | Keep it fine-grained (`sec-8k`, `benzinga`, `company-pr`, `reddit`), so features can later be split by source. |
| `published_at` | When the source says it was published | Taken from the source and timezone-aware. |
| `observed_at` | When **you** first had the text | Your ingestion time. It is often later than `published_at`, and it is the honest answer to "could I have traded on this?" Never back-fill it silently with `published_at` for historical data. The one exception is replay data, marked `collection: "replay"` ([ADR 0016](decisions/0016-replay-data-and-storage-split.md)). |
| `symbols` | Which stocks the text is about | Only companies the text is *about*, not every ticker mentioned in passing (see section 3). |
| `event_ids` | Optional links to structured events | For example `earnings:AAPL:2026Q4` or an EDGAR accession, so later steps can group a press release, its 8-K and the news coverage. |
| `url` | Optional link back to the original | For audit only. Not scored. |
| `source_type` | `news`, `filing`, `social`, `transcript` or `fed` | Required. The pipeline routes each document to the subgraph for its source type. |
| `collection` | `live` (default) or `replay` | `replay` marks text fetched later for a past window: `observed_at` is then set equal to `published_at` because no real first-seen time exists. Snapshots report the share (`replay_share`). |
| `section` | Transcripts only: `prepared` or `qa` | Routes the section to the prepared-remarks or Q&A subgraph. When absent, the ID suffix (`:prepared-1`, `:qa-2`) is used. |
| `text_kind` | `full` (default) or `summary`; summaries are used for event detection and relevance only, never for tone ([ADR 0020](decisions/0020-feature-definitions-summary-rule-timing.md)) | `summary` when the article page couldn't be read and only headline plus vendor summary were stored. |
| `engagement` | Optional count for social posts | Upvotes or the platform's equivalent, as observed at `observed_at`. Used for attention features, never scored. |

The pipeline uses `available_at = max(published_at, observed_at)` and scores only
documents available inside `(as_of − window, as_of]`. Getting the two timestamps
right is the most important part of preparing inputs.

## 2. Kinds of text input

Roughly ordered from most to least reliable as a timestamped, attributable signal.

### 2.1 Company press releases

Earnings results, guidance, product launches, M&A, executive changes. Companies
distribute them through wire services and on their investor-relations site.

- **Sentiment meaning:** how the company presents its own news. Always upbeat in
  wording ("record", "strong"), so tone-only scorers such as VADER read nearly
  every release as positive. The informative part is the *content*: a guidance cut
  phrased positively is still a guidance cut. This is where a financial LLM scorer
  helps most.
- **Timing:** wire timestamps are precise. Results usually come out before the open or
  after the close (16:00 ET), so after-close releases belong to the next session's
  features. The 16:00 snapshot handles that automatically if `available_at` is right.

### 2.2 Regulatory filings (SEC EDGAR)

- **8-K** (current report): material events within four business days. Item 2.02
  (results), 5.02 (executive departures), 1.01 (material agreements), 8.01 (other).
  Often a short cover page that attaches the press release as an exhibit, so
  deduplicate against 2.1 using `event_ids`.
- **10-Q / 10-K**: quarterly and annual reports. Long. Score sections rather than
  whole files: Management's Discussion and Analysis (MD&A) and Risk Factors. A
  well-known research result: *changes* in wording from the previous year's filing
  carry more information than the tone of a single filing (Cohen, Malloy & Nguyen,
  "Lazy Prices", *Journal of Finance*, 2020).
- **Form 4**: insider trades, filed within two business days. This is structured data,
  not prose, so treat it as a non-text feature (section 4).
- **Timing:** use EDGAR's **acceptance timestamp**, not the filing date. A filing
  accepted after the evening cutoff carries the *next* business day's filing date,
  so the filing date can be later than when the text was actually public.

### 2.3 News articles

Journalist and newswire coverage: Reuters, Bloomberg, Dow Jones, Benzinga, trade press.

- **Sentiment meaning:** a third party's framing of company events, plus rumours,
  scoops and context. The broadest coverage of any input, but it repeats: one
  earnings release produces dozens of near-identical stories.
- **Traps:** syndication (the same story under different IDs counts more than once;
  the README notes this), stories that mention many tickers, and stories later
  edited (keep the version you first saw, with its `observed_at`).

### 2.4 Earnings call transcripts

The prepared remarks and the analyst Q&A after results.

- **Sentiment meaning:** management's tone and confidence, and the questions analysts
  push on. The Q&A is less scripted than the release and often more informative.
- **Timing:** the call happens live, but transcripts appear minutes to hours later.
  Collected live, `observed_at` must be when *you* got the transcript, not the call start
  time. This project's transcripts are replay data, fetched later and marked as such.
  Long documents, so score segments (prepared remarks and Q&A are split into sections).

### 2.5 Analyst research and rating changes

Upgrades, downgrades, price-target changes, initiations.

- **Sentiment meaning:** an explicit professional opinion. Rating changes are usually
  delivered as short structured headlines ("X upgrades AAPL to Buy, PT $250"). The
  structured part (old rating, new rating, target) is cleaner as a numeric feature
  than as scored text. Full research reports are paywalled and usually not
  redistributable.

### 2.6 Social media and forums

Reddit (r/stocks, r/wallstreetbets), StockTwits, X, YouTube comments.

- **Sentiment meaning:** retail attention and mood. High volume, very noisy, full of
  sarcasm, slang and emojis that generic scorers misread ("this stock is going to
  the moon 🚀" versus "bagholding"). Attention (how much people post) is often a
  more robust signal than tone.
- **Traps:** bots and coordinated pumping, deleted posts (historical archives are
  incomplete and biased towards what survived), and restrictive API terms (see
  [data-sources.md](data-sources.md)).

### 2.7 Aggregated sentiment scores from vendors

Some news APIs return their own per-article or per-ticker sentiment numbers.

- These are **outputs of someone else's model**, not inputs. Store them as a
  separate feature with the vendor and version recorded. Don't feed them through
  this scorer. Vendors can change their models without notice, which silently
  breaks historical comparability.

## 3. Assigning text to stocks (`symbols`)

The pipeline never infers symbols, so whatever produces `symbols` decides what the
features mean.

- **Vendor tags** are the easiest option but inconsistent. Some tag every mentioned
  company, others only the main subject.
- **Prefer "about", not "mentions".** "Nvidia supplies chips to Microsoft" is mainly an
  NVDA story. Tagging MSFT too dilutes MSFT's signal. When unsure, keep only the primary
  subject.
- **Identifiers change.** Tickers get renamed (FB became META in 2022), reused by
  other companies after delistings, and split by share class (GOOG / GOOGL). Map text
  to a permanent company identifier first (the SEC **CIK** for US issuers), then to
  the ticker valid **at that date**.
- **Survivorship bias.** Build the stock universe from what was listed on each
  historical date, not today's index members. Otherwise a backtest silently drops
  companies that later went bankrupt or were acquired.

## 4. Non-text sentiment signals (separate features)

These measure positioning or expectations rather than tone. They are useful alongside
text sentiment, but they are numbers, so they belong in their own EDMP features, not in
this text scorer:

| Signal | What it reflects | Timing note |
| --- | --- | --- |
| Options put/call ratio, implied-volatility skew | Hedging demand and fear | Intraday. Requires options data. |
| Short interest | Bearish positioning | Published twice a month with a lag. Use the publication date, not the settlement date. |
| Insider buying and selling (Form 4) | Management's own trades | Use the EDGAR acceptance time. |
| Analyst rating and target changes | Professional opinion | Use the time the change was announced. |
| Search and attention volume | Retail attention | Values can be revised or rescaled after the fact. |
| Price momentum, abnormal volume | What the market already did | Already in EDMP's price features. Don't count it twice. |

## 5. Rules that keep the features honest

1. **Two timestamps, never invented.** `observed_at` records when you first saw the
   text. Backtests on re-downloaded history are research replays (see the README's
   time section), and such documents are marked `collection: "replay"`.
2. **One document, one stock, one set of labels.** Agents are stateless: each call sees
   one text and one symbol and returns closed labels plus a checked quote. They store no
   rationale and never see earlier outputs. This is a **precaution, not an established result**: saved model
   explanations *may* steer later choices regardless of the evidence. Whether they do
   is an open research question. A stated reason also can't show that a score was free
   of the model's own knowledge of what happened next, and no timestamp check catches
   that. The rule is also justified on its own terms: stateless labelled outputs are
   checkable, cacheable and comparable across models.
3. **Missing coverage is not neutral.** A stock with no documents gets count 0 and
   empty statistics. Small-cap stocks often have no coverage on most days.
4. **Pin the model, prompts and rules.** Never mix models, prompt versions or rule
   versions across dates in one training set.
5. **LLMs know history.** For dates before a model's training cutoff, an LLM scorer
   may know what happened next. Treat historical LLM backtests as optimistic. Only
   forward (live or paper) evaluation after the cutoff is clean.
