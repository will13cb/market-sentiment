# Data sources for stock sentiment

The landscape: where each kind of input described in [inputs.md](inputs.md) can come
from. **What this project actually uses, and how, is in
[data-provenance.md](data-provenance.md).** Prices, rate limits and terms change often. Figures here were checked in November 2026. **Confirm current
terms with the provider before you depend on a source**, especially for commercial use
or for storing and redistributing text.

## How to judge a source

| Question | Why it matters here |
| --- | --- |
| Does it give a precise publication timestamp with a timezone? | Becomes `published_at`. Date-only timestamps make intraday cutoffs guesswork. |
| Can you record when you first received each item? | Becomes `observed_at`. Only possible for data you collect live. Re-downloaded history has no real first-seen time. |
| Does it tag stocks, and how? | Becomes `symbols`. "Primary subject" tags are worth far more than "mentioned" tags. |
| How far back does history go, and is it point-in-time? | Backtests need archives that weren't later edited or cleaned of deleted items. |
| Can you store the full text? | Needed for rescoring with a new model, and for the evidence file. |
| Does it include delisted companies? | Avoids survivorship bias. |

## Recommended starting stack

1. **SEC EDGAR filings** (8-K first): free, official, precise acceptance timestamps,
   permanent company IDs (CIK). The cleanest place to start. *Used.*
2. **Company press releases** via wire services: the same events as the 8-K, usually a
   little earlier and in readable prose. *Covered through the 8-K's EX-99 exhibit.*
3. **One news API** for breadth. *Used: Finnhub (free tier).*
4. **Social media later**, once the pipeline is validated on cleaner sources. It is the
   noisiest input and has the most restrictive terms. *Optional: an Arctic Shift slice.*

## Official and free

### SEC EDGAR

- **What:** every public filing by US issuers: 8-K, 10-Q, 10-K, Form 4, S-1 and more.
- **Access:** JSON REST APIs on `data.sec.gov` (filing history per company, XBRL
  financial data), full-text search, bulk archives, and feeds of the latest filings.
- **Timestamps:** each filing has an *acceptance datetime*. Use it for `published_at`, not
  the filing date (see [inputs.md](inputs.md#22-regulatory-filings-sec-edgar)).
- **IDs:** the CIK is permanent per company, and accession numbers are unique per filing,
  which makes them good `document_id`s.
- **Rules:** at most **10 requests per second** across all your machines, and automated
  clients must send a **User-Agent header naming the organisation and a contact
  email**. Use a project-specific address, not a personal one in shared code.
- **Used** (8-K and 8-K/A): see [data-provenance.md](data-provenance.md) and
  [design.md, section 9](design.md#9-real-data-collection).
- **Re-registrations:** a company can start filing under a new CIK (ExxonMobil as
  ExxonMobil Holdings Corp. in 2026), so a fixed ticker → CIK map needs the old CIKs too.
- Sources: [Accessing EDGAR data](https://www.sec.gov/os/accessing-edgar-data),
  [Developer resources](https://www.sec.gov/developer), [data.sec.gov](https://data.sec.gov/).

### Company investor-relations sites and wire services

- **What:** press releases distributed through Business Wire, PR Newswire, GlobeNewswire
  and similar wires, and republished on company IR pages.
- **Access:** public web pages and RSS feeds. Check each site's terms before
  collecting automatically. Full historical archives with exact timestamps usually
  come through paid wire or news-vendor feeds.
- **Timestamps:** usually precise to the minute. Results land before the open or after the close.

### GDELT

- **What:** free global news monitoring, updated every 15 minutes: article URLs,
  extracted entities, themes and GDELT's own tone score.
- **Limits:** article metadata only, not full text. Company recognition is by
  organisation name, not ticker, and is noisy. GDELT's tone score is a vendor output
  (see [inputs.md 2.7](inputs.md#27-aggregated-sentiment-scores-from-vendors)). Better for
  macro attention than for clean single-stock signals.

### FINRA short interest

- **What:** short interest per stock, published twice a month. A non-text
  feature: use the **publication date** as availability, not the settlement date.

## News APIs (free tiers and paid plans)

### Alpaca News API (Benzinga content)

- History **back to 2015**, about 130+ articles per day, stocks and crypto, filters by
  symbol and date. REST for history, WebSocket for live headlines.
- Launched free during a beta, with limits tied to Alpaca market-data plans. Alpaca
  said pricing could change, so check the current plan.
- Sources: [historical news docs](https://docs.alpaca.markets/docs/historical-news-data),
  [launch announcement](https://alpaca.markets/blog/introducing-news-api-for-real-time-fiancial-news).

### Massive (formerly Polygon.io)

- Polygon.io **renamed itself Massive on 30 October 2025**. Existing keys still work,
  the old `api.polygon.io` base keeps working for an extended period, and the new base
  is `api.massive.com`.
- Ticker news endpoint with per-article ticker tags. Some responses include Massive's
  own sentiment insights. Store those as a vendor feature, not as input text.
- Sources: [Polygon is now Massive](https://massive.com/blog/polygon-is-now-massive),
  [News API post](https://ny5.massive.com/blog/new-and-improved-financial-news-api).

### Finnhub

- Company news per ticker: headline, summary, URL, publisher, timestamp. Free key, 60
  calls a minute. Third-party sources describe the free tier as about **one year** of
  company-news history; live news over WebSocket is premium.
- **Used** for the PoC windows ([data-provenance.md](data-provenance.md)). Two things
  found in practice: the `related` field tags every ticker a story mentions (roundups and
  peer stories come through), and the article page has to be fetched for full text, which
  failed for about 44% of articles (paywalls, scripts).
- Source: [API docs](https://www.finnhub.io/docs/api).

### Alpha Vantage `NEWS_SENTIMENT`

- Articles with ticker tags **and Alpha Vantage's own sentiment scores**. The free tier
  has a small daily request limit. Useful as a cross-check against this pipeline's
  scorer, not as a replacement.

## Institutional (paid, expensive)

Bloomberg, LSEG (Machine Readable News), Dow Jones Newswires, and analytics vendors such
as RavenPack. These offer precise timestamps (often to the millisecond), curated company
identifiers, point-in-time archives that include delisted companies, and licences for
quantitative use. This is the standard for serious backtests, and it is out of scope
unless an institution provides access.

## Earnings call transcripts

There is **no official free source**. Companies host live webcasts (audio) on their IR sites.
Transcripts come from vendors: S&P Capital IQ, LSEG, FactSet, Seeking Alpha and smaller
API providers, usually with restrictive licences. If you transcribe audio yourself,
`observed_at` is when your transcript finished, not when the call started.

**Used here:** a few Motley Fool transcript pages, free to read, fetched once and stored
privately, never republished. The pages also carry the site's own LLM-written summary,
which the collector removes ([data-provenance.md](data-provenance.md)).

## Social media

| Source | Status (November 2026) |
| --- | --- |
| **Reddit** | Free API tier for approved **non-commercial** use, about 100 queries per minute per OAuth client. Commercial use needs Reddit's written approval and a contract, with no published rate card. Secondary sources report tighter approval since late 2025, so verify with Reddit. |
| **StockTwits** | No public pricing. Official API access has changed over time, and some endpoints require approval. |
| **X (Twitter)** | Paid API tiers. Costly at research volume. |

**Used here (optional):** Arctic Shift, a community archive of Reddit, for r/stocks and
r/wallstreetbets inside the PoC windows. Deleted posts are missing from it.

Avoid scraping tools for these platforms: they usually break the terms of service.
Historical social archives also miss deleted posts, which biases backtests.
Sources: [Reddit API pricing summary](https://data365.co/blog/reddit-api-pricing) (secondary),
[StockTwits provider notes](https://providers.apievangelist.com/providers/stocktwits/) (secondary).

## Datasets for evaluating the scorer, not for features

- **Financial PhraseBank** (Malo et al., 2014): about 5,000 finance news sentences labelled
  positive, neutral or negative by annotators. The standard check of whether a scorer
  reads financial language correctly, for example VADER versus an LLM. It carries a
  non-commercial licence, and it has no timestamps, so it is unusable for features.
- **FiQA** sentiment task: financial headlines and microblog posts with sentiment scores.

Use these to choose and pin a scorer *before* building features. Never tune prompts on
backtest returns.

## Already available: AFDR

The [AFDR](https://github.com/will13cb/AFDR) project already collects documents with
`published_ts`, `retrieved_at` and `ticker`, and maps directly onto this pipeline's input
(see the main [README](../README.md#reuse-afdr)). For single stocks, its explicit `ticker`
links are the simplest first input.
