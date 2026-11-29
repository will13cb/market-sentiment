# What goes into EDMP

The sentiment workflow's outputs become features in [EDMP](https://github.com/will13cb/edmp_engine),
which holds 15 ETFs and backtests next-day moves. `market-sentiment-load-edmp` loads them;
nothing creates EDMP assets.

| Family | Table | Joins | Main columns in the view |
| --- | --- | --- | --- |
| Fed (FOMC statements, press conferences, minutes) | `macro_sentiment_snapshots` | every ETF, by date | `fed_stance_balance`, `fed_statement_presser_gap`, `fed_guidance_certainty` |
| ETF rollup of stock sentiment | `etf_sentiment_snapshots` | XLK, XLE, XLF, XLV, QQQ, SPY | `etf_sentiment_tone_mean`, `_fact_perception_gap`, `_management_tone`, `_qa_pressure`, `_covered`, `_coverage_share` |
| Per stock | `agent_sentiment_snapshots` | a stock, once EDMP has it as an asset | `sentiment_tone_mean`, `sentiment_fact_perception_gap`, … |
| Event agents (ADR 0022) | `agent_event_features` | a stock, once EDMP has it | `events_in_window`, `events_claims_supported`, … |

The view with everything is `analytics.v_training_dataset_with_etf_sentiment`. A row gets the
latest snapshot available at 16:00 New York on its trading date, of the pinned version
(model, rules, prompts, window), and no older than the window (168 hours).

## The ETF rollup

`config/etf_map.json` (version `etf-map-1`) says which scored stocks stand for which ETF:

| ETF | Stocks |
| --- | --- |
| XLK | AAPL, MSFT, NVDA |
| XLE | XOM |
| XLF | JPM |
| XLV | UNH |
| QQQ | AAPL, MSFT, NVDA, AMZN, GOOGL, META, TSLA |
| SPY | all 10 |

An ETF's value is the **equal-weighted mean over the mapped stocks that had scored documents**
at that cutoff. `covered` and `coverage_share` say how many did. No coverage gives null, not 0.

**Simplifications, stated:**
- **Fixed, equal weights.** No point-in-time holdings or weights. XLK is roughly 40% these three
  stocks, XLE about a quarter XOM, and XLF and XLV are each one stock out of dozens. The
  traps of a proper rollup are in [later-etfs-and-macro.md](later-etfs-and-macro.md).
- **Unmapped ETFs** (IWM, TLT, IEF, SHY, HYG, XLU, XLI, GLD, UUP) get only the Fed features.
  How a hawkish Fed maps to bonds or gold is for the model to learn, not hard-coded.
- **Replay data.** The corpus is a research replay (`replay_share` > 0): the rows show the
  join works, they are not backtest evidence.

## Load

```bash
EDMP_DATABASE_URL=postgresql://… market-sentiment-load-edmp --run-dir data/runs/poc-v2 --apply-schema --no-stocks --pin
```

`--no-stocks` loads the Fed and ETF rows only, for an EDMP without the stocks as assets. Add
the stocks to EDMP (`edmp_patch/assets_stocks.csv`) to load the per-stock and event features too.

## Loaded into a real EDMP (2026-11-29)

EDMP was built from `will13cb/edmp_engine` (`make training_dataset`, prices since 2018:
33,270 training rows, 15 ETFs), then `poc-v2` was loaded with `--no-stocks`: 20 Fed
snapshots and 294 ETF rows. In `v_training_dataset_with_etf_sentiment`, since June 2026
(125 trading days per ETF):

| ETF | Days with Fed features | Days with ETF tone | Mean coverage share |
| --- | --- | --- | --- |
| SPY | 50 | 58 | 0.23 |
| QQQ | 50 | 44 | 0.23 |
| XLK | 50 | 33 | 0.23 |
| XLE | 50 | 20 | 0.28 |
| XLF | 50 | 15 | 0.21 |
| XLV | 50 | 15 | 0.21 |
| other 9 | 50 | 0 | — |

Coverage is low because the corpus collects each stock only around its own earnings
window, so on most days one of XLK's three stocks has news in the window. More years of
continuous collection fix this, not the rollup.

## Backtest: later

The scored corpus covers 49 cutoffs from June to November 2026 (two earnings seasons, four
FOMC meetings). EDMP's walk-forward backtest runs from 2018, so these features would be
missing on almost every row. The backtest waits until more years are collected and scored.
