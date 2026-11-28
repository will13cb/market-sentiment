# Weighing news importance

**Status: plan, not built.** This note records who decides how much each piece of
news matters, and the evaluation harness needed to decide it honestly.

"How much does this news matter?" is, for trading, the question "how much does it
predict returns?" Whoever answers it is making a return prediction. That decision
belongs where it can be validated out of sample.

## Three layers, one job each

| Layer | Who | Job | Example |
| --- | --- | --- | --- |
| **Measurement** | LLM subagents (or VADER) | Record what each document says. No judgement of price impact. | `event_type: guidance_cut`, `direction: negative`, `magnitude: large`, plus a `quote` that code checks against the text |
| **Bookkeeping** | Fixed rules, chosen in advance and versioned | Definitions, not predictions | Count one event once across syndicated copies. Time-decay by age. Bucket by event type. |
| **Weighing** | A supervised model trained on past outcomes, with walk-forward folds and an embargo | Learn how much each kind of news predicts returns | Learns that a guidance cut matters more than a product launch, possibly by sector |

**The researcher** sits above all three and sets the categories, the model type,
its constraints and the evaluation protocol, all fixed before looking at test results.

## Why not let the LLM weigh

- **It can't be validated.** Prompt-defined weights aren't fitted to data, so there's
  no out-of-sample check on them.
- **It invites hindsight.** Judging importance is exactly where a model's knowledge
  of what happened next can leak in, and its stated reasons can't show that it didn't.
- **It can't adapt.** Prompt weights stay fixed when markets change. Learned
  weights are refitted on the next window.

## Why not hand-tune the weights

Hand-set weights are fine as a **fixed prior or baseline chosen before backtesting**.
Adjusting them after seeing backtest results is overfitting by hand.
**Equal weighting** is the default every learned weighting must beat.

## Making the weights learnable

The model can only learn weights for categories the features expose. Per symbol
and snapshot, add the count and mean score for each event bucket:

`earnings`, `guidance`, `m&a`, `legal_regulatory`, `analyst`, `product`, `other`

This changes `aggregate` and `FeatureRow`, so it needs a `schema_version` bump (also
in `sql/001_sentiment.sql`).

Caveats:

- **Event data is sparse.** A large stock may have only a few guidance cuts a year.
  Keep the buckets few, and use regularisation or pooling across stocks.
- **Check that the weights are stable.** A weight that flips sign between folds means
  the model hasn't learned a real effect.

## What about reinforcement learning?

Full RL is for sequential decisions where actions change what happens next. Weighing
news doesn't work like that: a weight of 0.8 instead of 0.3 changes neither the next
document nor the next price. The problem is:

- **supervised learning:** features in, the following return as the label, with the
  fitted coefficients as the importance weights; or
- **a contextual bandit**, if the weights should adapt online: predict, observe the
  outcome, update, strictly in time order.

Full RL would add its costs without its benefits. The "environment" is one
historical path replayed, signal-to-noise is very low, events are sparse, and the
policy learns to exploit backtest quirks.

**Where RL does fit:** portfolio construction and execution. Positions carry over and
trading costs depend on current holdings, so actions do change future state. Try it
there only once the features have shown signal.

**Avoid RL fine-tuning the LLM scorer on returns.** It turns the measurement layer
into a return predictor. Every walk-forward fold would need its own fine-tuned model,
or the test period leaks into the weights. And rewarding outputs on noisy returns may
reinforce whatever reasons happened to coincide with profit.

## The harness

The harness matters more than the learner. Any learner plugs in and faces the same
tests:

1. **Point-in-time features**, as the pipeline already produces them.
2. **A clean label:** for example, the next-day return relative to the market or
   sector, starting **after `as_of`** (from the next open), never including the
   same day's close.
3. **Walk-forward or prequential evaluation:** predict, then update, in time order.
   Prequential evaluation makes leakage structurally impossible for online learners.
4. **Purging and an embargo** wherever label windows overlap (López de Prado,
   *Advances in Financial Machine Learning*, 2018).
5. **Trading costs** applied before any result is reported.
6. **A trial log.** Every configuration tried counts as a trial, hyperparameter
   searches included. Correct the final result for the number of trials with the
   deflated Sharpe ratio (Bailey & López de Prado, *Journal of Portfolio Management*,
   2014), or the best of many tries will look like an edge.
7. **Fixed baselines:** price-only, equal-weight sentiment, regularised linear weights.

## Order of work

Move to the next step only after the previous one is beaten out of sample on the
same folds:

1. Equal-weight sentiment (today's `aggregate`)
2. Event-bucket features with regularised supervised weights
3. A contextual bandit, if adapting over time helps
4. RL, at the portfolio layer only

## Open question: where the harness lives

EDMP already has folds, an embargo, trading costs and calibration checks. The
harness probably belongs **in EDMP**, extending its evaluation, with this repo
supplying features. Check EDMP's evaluation code before building anything here.
