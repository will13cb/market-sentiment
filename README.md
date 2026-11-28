# Archive (data only)

Append-only raw documents collected by `market-sentiment-collect`, committed by the
`collect-edgar` GitHub Actions workflow on the `main` branch. Never edit or rewrite files
here; collectors only append.

- `raw/edgar/YYYY-MM-DD.jsonl`: provenance per filing (URLs, hashes, Accepted and fetch times)
- `documents/YYYY-MM-DD.jsonl`: documents in the pipeline's input contract
- `events/YYYY-MM-DD.jsonl`: known events for coverage
- `index/edgar_seen.txt`: accession numbers already collected

The date in each file name is the UTC fetch date. `observed_at` is the fetch time, which
can only be recorded live: this is why the archive exists.
