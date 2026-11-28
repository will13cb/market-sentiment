# 0014. Quarantine a failing step instead of stopping the run

- **Status:** accepted (chosen by the project owner)
- **Date:** 2026-11-28

## Context

Until now, any step with no valid answer after 3 attempts stopped the whole run. On the
synthetic set that was useful, because every failure was a design bug. At real volume (10
stocks, several runs a day), one odd document would block a whole day of snapshots.

## Decision

A step that still has no valid answer after retries, or whose quote fails the check, is
written to `quarantine.jsonl` with its stage, stock, document IDs and error, and the run
continues:

| Stage | What happens to the output |
| --- | --- |
| `extract`, `validate` | The document gets no measurement |
| `group` | Every document in the block becomes its own story (`method: "failed"`) |
| `relate` | The relation is `uncertain` (`method: "failed"`) |
| `read` | No reading for that stock |

Each snapshot reports `quarantined_count`. `--strict` restores the old behaviour, and tests
use it. Running out of budget (`BudgetExceeded`) and infrastructure errors still stop the run:
they are not about one document.

## Consequences

- A day's snapshots survive one bad document, and every failure is recorded and countable.
- A quarantined document is missing from the features. `quarantined_count` makes that
  visible, so it isn't mistaken for "no news".
- Recurring quarantines point at a prompt or a source problem, and should be reviewed, not
  ignored.
