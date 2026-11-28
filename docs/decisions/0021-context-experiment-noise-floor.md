# 0021. Context experiment: a noise floor and an analysis plan fixed in advance

- **Status:** accepted
- **Date:** 2026-11-28

## Context

The context-sensitivity experiment (`src/market_sentiment/context_experiment.py`) measures
the same news article from the headline, headline + vendor summary, the first 1,500
characters, and the full text, and compares each shorter input's labels with the full-text
labels. On its own, a disagreement says nothing: labels also change when the input does not
change at all (ADR 0013: at temperature 0, 92% of labels were unanimous across 3 samples,
so about 8% were not). Without a measure of that, "the summary changed 12% of directions"
can't be told apart from noise. The analysis also had many possible comparisons (11 fields
× 3 inputs, plus breakdowns by publisher and length), which invites picking the striking
ones after seeing the results.

## Decision

1. **Noise floor.** A fifth condition, `full_rerun`, measures the same full text again
   through new sample numbers (`OffsetSamples`: samples 3–5 when `--samples 3`). Sample
   numbers are part of the cache key, so these are new calls at the same model, prompt and
   temperature, not replays of the `full` answers. `full_rerun` vs `full` is how often a
   majority label changes by chance.
2. **Excess disagreement.** Each shorter input is judged by its disagreement with `full`
   *minus* the floor's, paired per article (an article where the rerun already disagrees
   adds nothing), with a 95% bootstrap interval over articles. The same is reported for
   direction flips and absolute tone difference.
3. **Ordered labels** (`magnitude`, `hedging`, `intensity`) also get a quadratic-weighted
   kappa, because small vs large is a bigger miss than small vs medium.
4. **Analysis plan, fixed before the full run.**
   - Primary outcomes: excess disagreement on `event.direction` and `event.magnitude`, for
     `summary` vs `full`.
   - A shorter input "changes the measurement" for a field only if the lower end of its 95%
     interval is above 0. An interval that includes 0 is reported as "no difference
     detected at this sample size", not as "summaries are as good".
   - Everything else (other fields, `headline` and `lead1500`, kappas, breakdowns by
     publisher and length) is exploratory and labelled as such. With about 33 comparisons,
     one or two intervals will exclude 0 by chance.
   - The result is reported whichever way it comes out.
5. **What it does not measure.** Without hand labels this is *sensitivity*, not
   correctness: a shorter input that disagrees with full text is not shown to be wrong. The
   `summary` condition is a different text by a different writer, while `lead1500` is the
   same text cut short. Comparing the two separates "less context" from "different text"
   only descriptively.

## Consequences

- The experiment costs about a fifth more: one extra full-text measurement per article,
  the most expensive condition. Rerunning over articles already measured reuses the cached
  answers and pays only for `full_rerun`.
- A run without `full_rerun` rows still reports agreement and kappa; the excess fields are
  `null`.
- Licensed text stays out of the repository: the report quotes only aggregate metrics and
  document IDs, and `labels.jsonl` and `metrics.json` stay under git-ignored
  `data/experiments/context/`.
- This supports ADR 0020's rule (no narrative from summaries) with evidence, or shows the
  rule is stricter than it needs to be. Either outcome is worth reporting.
