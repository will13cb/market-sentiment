# Later: ETFs and macro

**A first, simple version is built:** a fixed equal-weighted ETF map ([edmp-inputs.md](edmp-inputs.md)). The rest of this page is the plan for doing it properly.

The pipeline scores **individual stocks**. This page
records the plan for ETF and macro sentiment, and the traps to avoid, so the
stock-level design stays compatible with it.

The plan has two routes, which can be combined:

1. **Bottom-up:** build an ETF's sentiment from its constituent stocks, optionally
   grouped into clusters.
2. **Top-down:** score macro news (rates, inflation, Fed) as a separate feature
   family. **First step under way:** FOMC statements, press conferences and minutes are
   collected ([data-provenance.md](data-provenance.md)), and a Fed subgraph producing a
   separate macro snapshot is the next build ([roadmap, P2](roadmap.md#proof-of-concept-stage-now)).
   It measures what the Fed said; how that maps onto each stock or ETF stays the open
   research question below.

## 1. Combining constituents into an ETF score

| Issue | What to do |
| --- | --- |
| **Holdings change** | ETF holdings and weights change through rebalances, additions and removals. Use the holdings and weights **as of each snapshot date**, never today's list. Otherwise you get survivorship bias and lookahead. Issuers publish daily holdings files, but archived history is often a paid dataset. |
| **Weighting** | Market-cap weights match the ETF, but news coverage is skewed. In QQQ, a few mega-caps get most of the stories, so a cap-weighted score mostly reflects five companies. Compare cap-weighted, equal-weighted and coverage-adjusted versions. |
| **Coverage** | Export the **coverage share** with every ETF score: the combined weight of holdings that had at least one document in the window. Low coverage means "little news", not "neutral". This is the same rule as `sentiment_document_count` for stocks. |
| **Double counting** | One story tagged AAPL and MSFT counts twice in an ETF holding both. When combining, deduplicate by `document_id` and `event_ids`. |

## 2. Clustering

Group constituents by how they behave together (for example correlated returns or
similar news), then compute sentiment per cluster.

- **Fit only on the past.** Clustering on the full history uses future co-movement,
  which leaks future information. Fit on a trailing window, refit on a fixed
  schedule, and store each date's cluster assignment like any other point-in-time
  input.
- **Cluster labels drift.** Membership and numbering change between refits, so
  "cluster 3 sentiment" isn't comparable over time unless you match clusters across
  refits (for example by overlap with the previous assignment).
- **Keep a stable baseline.** Sector and industry groupings (GICS, or SIC codes from
  SEC EDGAR) don't drift. Compare clusters against them, so any value clustering adds
  is measured, not assumed.

## 3. Macro moves

- **Mapping is a research assumption.** "Hawkish Fed" has no fixed sign: it may hurt
  long bonds (TLT) and growth stocks while helping some financials. Don't hard-code
  a sign per ETF.
- **Use a separate feature family.** Macro documents need their own inputs (FOMC
  statements, CPI and jobs releases, central-bank speeches) and their own scorer
  prompt. Hawkish/dovish is a different axis from positive/negative tone. Don't fold
  them into the stock-tone average.
- **Link macro to assets through measured sensitivity.** Estimate each ETF's
  sensitivity to rates or factor moves from **past** prices only (trailing window),
  then combine it with macro sentiment as an explicit, separate feature.
- **Timestamps.** Scheduled releases have exact publication times (CPI at 08:30 ET,
  FOMC statements at 14:00 ET), which makes `available_at` easy to get right. Use the
  release time, not the date.

## 4. How it fits the current design

```mermaid
flowchart LR
    stocks["Stock pipeline (today)<br/>snapshots + measurements"] --> rollup["ETF rollup step (later)"]
    holdings[("Point-in-time holdings<br/>and weights")] --> rollup
    clusters[("Point-in-time cluster<br/>assignments")] -.-> rollup
    rollup --> etf["ETF snapshot:<br/>aggregation label<br/>+ coverage share"]
    macro["Macro pipeline (later)<br/>own documents and prompt"] --> macrofeat["Macro features<br/>separate family"]
    etf --> edmp[("EDMP")]
    macrofeat --> edmp
```

- **The stock graph stays unchanged.** The ETF rollup is a separate step after it. It
  reads per-stock measurements and snapshots plus point-in-time holdings, and writes ETF
  snapshots labelled with the aggregation method.
- **New fields need a schema version bump.** Holdings coverage and cluster IDs mean a new
  snapshot `schema_version`.
- **EDMP.** Loading into EDMP is deferred for stocks too
  ([ADR 0006](decisions/0006-defer-edmp-integration.md)); ETF rows would follow the same
  path once it exists.
- **Evaluation stays the same.** Compare against the price-only baseline using EDMP's
  folds, embargo and costs. No edge is assumed.
