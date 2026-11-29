# Patch for will13cb/edmp_engine: add the 10 stocks

EDMP's universe (`config/assets.csv`) is 15 ETFs. The sentiment loader never creates
assets, so stock snapshots and event features only reach EDMP once the stocks are there.
This session can only read edmp_engine, so the change is a file to apply there.

1. Append `assets_stocks.csv` to edmp_engine's `config/assets.csv` (same columns: symbol,
   name, asset_type, currency, exchange, source).
2. Re-run EDMP's ingestion so `staging.assets` and the price-based features and labels
   include them.
3. Here: `market-sentiment-load-edmp --run-dir data/runs/poc-v2 --apply-schema --pin`
   (loads Fed and stock snapshots, and the agents' event features from `events/`).

The exchanges are given for completeness; EDMP doesn't use them in features.
