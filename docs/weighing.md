# Weighing news importance

**Status: plan, not built.** This note covers who decides how much each piece of
news matters, how to tune that decision with a quant model (an upgraded EDMP)
without fooling yourself, and how to measure the result.

"How much does this news matter?" is, for trading, the question "how much does it
predict returns?" Whoever answers it is making a return prediction. That decision
belongs where it can be validated out of sample.

**In short:**

- LLMs measure what news says. Fixed rules do the bookkeeping. A model trained on
  past outcomes decides the weights.
- Tune the weights in a **nested walk-forward loop**. Adjustments happen inside
  training data, and the outer test results are only reported.
- Keep a **lockbox** period untouched until the end. Count every trial, and run
  forward on new data before believing any edge.
- Compare weightings by **information coefficient**. Judge finalists by
  cost-adjusted returns and stability across folds, always against the same baselines.
- History is fine as **numbers**. Whether an LLM should also see its **own earlier
  verdicts or reasons** is tested as a separate memory arm, not assumed either way.

## 1. Three layers, one job each

| Layer | Who | Job | Example |
| --- | --- | --- | --- |
| **Measurement** | LLM specialist agents | Record what each document says. No judgement of price impact. | `event_type: guidance_cut`, `direction: negative`, `magnitude: large`, plus a `quote` that code checks against the text |
| **Bookkeeping** | Fixed rules, chosen in advance and versioned | Definitions, not predictions | Count one event once across syndicated copies. Time-decay by age. Bucket by event type. |
| **Weighing** | A model trained on past outcomes | Learn how much each kind of news predicts returns | Learns that a guidance cut matters more than a product launch, possibly by sector |

**The researcher** sits above all three and sets the categories, the model type,
the search space and the evaluation protocol. These are fixed before looking at
test results, and every later change is logged (see section 5).

## 2. Who should not weigh

**Not the LLM:**

- **It can't be validated.** Prompt-defined weights aren't fitted to data, so there's
  no out-of-sample check on them.
- **It invites hindsight.** Judging importance is exactly where a model's knowledge
  of what happened next can leak in, and its stated reasons can't show that it didn't.
- **It can't adapt.** Prompt weights stay fixed when markets change. Learned
  weights are refitted on the next window.

**Not hand-tuned weights adjusted after seeing backtests.** That is overfitting by
hand, even when each step feels reasonable. Hand-set weights are fine as a
**fixed prior or baseline chosen before backtesting**. **Equal weighting** is the
default every learned weighting must beat.

## 3. Only one layer learns

If EDMP's model learns how much each feature matters **and** separately tuned hand
weights feed into it, two layers are fitting the same signal. Choose one:

| Option | How | When |
| --- | --- | --- |
| **A (start here)** | Feed raw event-bucket features into EDMP. Its model does all the weighing. | Simplest. EDMP already has folds, an embargo and costs. |
| **B (comparison)** | Build one weighted sentiment score per snapshot, with weights tuned in the inner loop (section 5), and give EDMP that single feature. | Useful when the data is too sparse for EDMP to learn per-bucket weights reliably. |

## 4. Making the weights learnable

A model can only learn weights for categories the features expose. The agent
snapshots already do this: `event_type_counts` and `event_type_tone` give the count and
mean tone per event bucket (`earnings`, `guidance`, `m_and_a`, `legal_regulatory`,
`analyst`, `product`, `macro`, `other`), alongside the claim-status, crowd, fact-vs-perception
and coverage features ([design.md, section 7](design.md#7-snapshot-output-agents-1)).
New buckets mean a new `schema_version` for the snapshot.

- **Event data is sparse.** A large stock may have only a few guidance cuts a year.
  Keep the buckets few, and use regularisation or pooling across stocks.
- **Missing isn't zero.** A bucket with no documents keeps count 0 and an empty
  mean, as today.

## 5. The tuning loop

The plan is to try a weighting, evaluate it with the quant model, and adjust. That
loop is the biggest overfitting risk in the project. Each time you look at test
returns and change something, that test period stops being out of sample. The
structure below keeps the loop honest.

```mermaid
flowchart LR
    subgraph outer["Outer walk-forward fold k"]
        direction LR
        train["Training period"] --> inner["Inner loop:<br/>tune weights on<br/>training data only"]
        inner --> chosen["Chosen weights"]
        chosen --> test["Outer test period:<br/>report only"]
    end
    test --> log[("Trial log")]
    log --> lockbox["Lockbox period:<br/>evaluated once at the end"]
    lockbox --> forward["Forward run:<br/>paper trading after the<br/>LLM training cutoff"]
```

### 5.1 Tune inside, evaluate outside (nested walk-forward)

In each outer fold, an **inner** walk-forward loop picks the weights using only that
fold's training period. The chosen weights are then applied **once** to the outer
test period. The outer results therefore measure the **whole tuning procedure**
("weights chosen this way"), not one hand-picked weight set. That is the honest
thing to report.

Apply **purging and an embargo** at both levels wherever label windows overlap
(López de Prado, *Advances in Financial Machine Learning*, 2018).

### 5.2 Automate the adjustments; humans change only the search space

You can't nest yourself: once you've seen outer results, you can't unsee them. So the
adjusting happens in code inside the inner loop. You still decide:

- which event buckets exist and which weights may vary;
- the regularisation and model type;
- the decay and deduplication rules.

**Each change to these, made after seeing outer results, is logged as a new trial.**

### 5.3 Lockbox

Reserve the most recent stretch, for example 12–18 months, before any tuning
starts. Don't evaluate on it until the search is finished, then evaluate it **once**.
If the result disappoints and you go back to adjusting, the lockbox is spent: it is
no longer held out, and the next one is a new period.

### 5.4 Count trials and correct for them

Every configuration evaluated on outer folds goes in the trial log: its search space,
its date, and its results. Correct the final result for the number of trials with the
**deflated Sharpe ratio** (Bailey & López de Prado, *Journal of Portfolio Management*,
2014), or the best of many tries will look like an edge.

### 5.5 Forward run

Finally, paper-trade on dates **after the LLM scorer's training cutoff**. This is the
only test free of both your tuning and the model's hindsight.

## 6. What to measure

| Metric | What it is | Use it for |
| --- | --- | --- |
| **Information coefficient (IC)** | Rank (Spearman) correlation between the signal at `as_of` and the following returns, computed per date, then averaged. Report the mean, its spread, and the mean divided by the spread. | **Comparing weightings inside the loop.** Far less noisy than P&L, so it separates weightings with less data. |
| **Cost-adjusted returns and turnover** | Returns after trading costs, and how much the positions change. | **Judging final candidates.** A weighting that churns positions can have good IC and still lose money after costs. |
| **Stability** | IC and fitted weights in **every** fold, not just the average. | **Robustness.** A weighting that wins in three folds and badly loses in two isn't robust. A weight that flips sign between folds isn't a real effect. |
| **Baselines** | Price-only, and equal-weight sentiment. | **The bar to clear.** Evaluate them through exactly the same loop, folds and costs. |

Notes on IC:

- **Cross-sectional IC needs breadth.** With only a handful of stocks per date, the
  per-date correlation is very noisy. For a small universe, also report
  **time-series IC** per stock (signal against that stock's own following returns),
  and pool across stocks.
- **The label must start after `as_of`.** For example, the return relative to the
  market or sector from the next open, never including the same day's close.

## 7. Two feedback loops, kept separate

The project has two things to adjust, judged by different evidence:

| What you're adjusting | Judge it by | Never by |
| --- | --- | --- |
| **Measurement:** extraction prompts, event categories, scorer choice | Agreement with a hand-labelled sample, automatic quote checks, Financial PhraseBank | Returns |
| **Weighing:** how much each kind of news counts | IC and cost-adjusted returns through the nested loop (section 5) | Prompt intuition or a single backtest |

If extraction prompts are tuned on returns, the measurement layer quietly becomes a
return predictor, and measuring and weighing are no longer separate.

## 8. History inputs and an optional memory arm

"Yesterday's outputs" covers three different things. They are handled differently:

| Input | Allowed? | How |
| --- | --- | --- |
| **Earlier numbers**: snapshots and features as of earlier dates (`tone_change`, event counts, coverage) | **Yes** | Point-in-time, produced the same way every day. Lagged features are normal model inputs. The store's history already provides them. |
| **Realized outcomes** of earlier decisions | **Only inside the prequential loop** | Usable once realized before the new decision time. Each update is a tuning step: it follows the walk-forward protocol and counts in the trial log. |
| **The model's own earlier verdicts or reasons** (for an LLM learner) | **Not in the default path; tested in a memory arm** | Whether stored reasons steer later judgements is an open research question, not an established effect. The practical costs are certain: results depend on replay order, and a change on one date flows into every later date. |

**Default (stateless) arm.** Every call sees point-in-time numbers and labels only, never
its own earlier outputs. Dates run in any order and in parallel, and the cache key is the
prompt.

**Memory arm (experimental).** Identical, plus the learner's own earlier output in its
context. It is valid only under these rules:

1. **Same everything else:** the same documents, model, prompt version, walk-forward folds
   and lockbox as the default arm. The memory is the only difference.
2. **Strict replay order:** dates are processed oldest first. The cache key includes the
   memory contents, so a replay reproduces exactly.
3. **Memory format fixed in advance:** verdicts only, verdicts plus reasons, or reasons
   only. Each format is a separate arm and a separate trial.
4. **A placebo arm:** the same amount of memory, taken from a different date or stock. If
   real and placebo memory change results equally, the effect comes from extra text in
   context, not from the learner's own past.
5. **Measured, not assumed:** compare out of sample on IC, cost-adjusted returns and
   stability. Also measure **persistence**: how much today's verdict follows yesterday's
   beyond what the evidence explains.
6. **Stateless stays the default** until the memory arm beats it out of sample.

Planned and reported as its own study (arms, placebo and metrics fixed before results are
seen), this comparison would also be a legitimate applied test of the confabulation
hypothesis. Results from the default pipeline alone can't serve that purpose, because it
was designed around the hypothesis.

## 9. What about reinforcement learning?

Full RL is for sequential decisions where actions change what happens next. Weighing
news doesn't work like that: a weight of 0.8 instead of 0.3 changes neither the next
document nor the next price. The problem is:

- **supervised learning:** features in, the following return as the label, with the
  fitted coefficients as the weights; or
- **a contextual bandit**, if the weights should adapt online: predict, observe the
  outcome, update, strictly in time order. This "prequential" evaluation makes
  leakage structurally impossible.

Full RL would add its costs without its benefits. The "environment" is one
historical path replayed, signal-to-noise is very low, events are sparse, and the
policy learns to exploit backtest quirks.

- **Where RL does fit:** portfolio construction and execution. Positions carry over
  and trading costs depend on current holdings, so actions do change future state.
  Try it there only once the features have shown signal.
- **Avoid RL fine-tuning the LLM scorer on returns.** It turns the measurement layer
  into a return predictor (see section 7). Every outer fold would need its own
  fine-tuned model, or the test period leaks into the weights. And rewarding outputs
  on noisy returns may reinforce whatever reasons happened to coincide with profit.

## 10. Order of work

Move to the next step only after the previous one beats the baselines out of sample,
through the same loop:

1. Equal-weight sentiment (the snapshot's `tone_mean`), evaluated in the loop to set the bar
2. Event-bucket features, weighted by EDMP's model (option A)
3. A tuned single score (option B), as a comparison
4. A contextual bandit, if adapting over time helps
5. RL, at the portfolio layer only

Each step can be run as a stateless arm and, optionally, a memory arm (section 8).

## 11. Open question: where the harness lives

EDMP already has folds, an embargo, trading costs and calibration checks. The nested
loop, the lockbox, the trial log and the IC reporting probably belong **in an upgraded
EDMP**, with this repo supplying point-in-time features. Check EDMP's evaluation code
before building anything here.
