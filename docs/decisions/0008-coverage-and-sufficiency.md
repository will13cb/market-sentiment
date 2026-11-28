# 0008. Coverage measures and a sufficiency flag

- **Status:** accepted
- **Date:** 2026-11-28

## Context

A snapshot built from two Reddit posts and one built from a filing, wire coverage and a
busy forum look identical if only averages are reported. The question is whether the
analysed stories are enough to say something.

## Decision

Compute four deterministic measures per snapshot: known-event coverage (against official
records), a Chapman capture–recapture estimate of the total number of stories
(professional sources and social posts as the two captures), source breadth against the
source mix expected for each event type, and a sufficiency flag with listed reasons, using
thresholds fixed in `rules.py`.

## Consequences

- Missing coverage is explicit and comes with reasons.
- The capture–recapture estimate assumes independent sources. Social media reacting to news
  violates that, so the estimate is rough and documented as such.
- Known-event coverage depends on supplying `events.jsonl`; without it the measure is empty.
