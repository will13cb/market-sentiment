# 0015. EDGAR 8-K collector, append-only archive branch, GitHub Actions schedule

- **Status:** accepted (choices by the project owner)
- **Date:** 2026-11-28

## Context

`observed_at`, the time we first saw a text, can only be recorded live. A clean forward
period after the model's training cutoff is the only evaluation free of LLM hindsight. Both
need calendar time, so real collection should start before the measurement is final. The
cloud container is temporary, so the archive needs a durable home. The first source should be
free, official and precisely timestamped.

## Decision

- **Source:** SEC EDGAR 8-K and 8-K/A filings for 10 large caps (`config/universe.json`). News
  APIs come later.
- **Collector:** `market-sentiment-collect edgar`, standard library only.
  - `published_at` is the "Accepted" time from the filing index page (Eastern → UTC). The
    submissions JSON's `acceptanceDateTime` is kept in provenance, because its timezone is
    ambiguous.
  - `observed_at` is the fetch time.
  - It fetches the 8-K body (cover page trimmed) and `EX-99` exhibits, capped at 8,000
    characters, all sharing the event ID `sec:<accession>`.
  - It writes one known event per filing, from the items (2.02 earnings, 2.01 m_and_a,
    otherwise other).
- **Archive:** append-only JSONL per fetch date (`raw/edgar/`, `documents/`, `events/`) plus an
  accession index. Existing files are never rewritten.
- **Schedule and storage:** a GitHub Actions workflow (`collect-edgar`), every 2 hours on
  weekdays and daily at weekends, commits to an `archive` branch of this repository. It makes
  no LLM calls and costs nothing.
- **SEC fair access:** at most 10 requests per second, with backoff. `SEC_USER_AGENT` names the
  requester and a contact email; it is a repository variable, never committed.

## Consequences

- Real, honestly timestamped filings accumulate from the first scheduled run, at no cost.
- Filings are formal text. News and social sources are still needed for perception
  features.
- `observed_at` granularity is the schedule (about 2 hours), and GitHub may start scheduled
  runs late. The timestamps stay honest, just coarse.
- The ticker-to-CIK map is fixed config, so it isn't point-in-time if the universe changes.
- The test workflow skips the `archive` branch, which holds data, not code.
