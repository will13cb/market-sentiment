# Synthetic examples

**Everything in this folder is fictional.** The companies are real tickers so that symbol
handling looks realistic, but every document, number, quote and event is invented for
testing. All sources and IDs start with `synthetic`. Do not treat any of it as news.

- `documents.jsonl`: 20 news articles, filing excerpts and Reddit-style posts about AAPL,
  MSFT and NVDA over two days (2026-11-09 and 2026-11-10). It covers syndicated copies, a
  rumour repeated on social media, sarcasm, a crowd split on NVDA, a prompt-injection
  attempt, a passing mention and one document published after the second cutoff.
- `events.jsonl`: known events for the coverage measure, including one (an NVDA dividend
  filing) that no document covers.

Run both days, oldest first, so the second snapshot can report change over time:

```bash
market-sentiment --stub --input examples/documents.jsonl --events examples/events.jsonl \
  --symbols AAPL MSFT NVDA --as-of 2026-11-09T23:00:00Z 2026-11-10T23:00:00Z
```
