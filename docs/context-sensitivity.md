# How much text do the agents need? A context-sensitivity experiment

**Question.** If an agent reads less of an article (the headline, the vendor's two-line
summary, the opening 1,500 characters), does it give the same labels as when it reads the
full text?

**Short answer.** No. With the headline or the summary, the direction label matches
full text only **55–63%** of the time. With the first 1,500 characters it matches **81%**.
The errors are rarely reversals (about 2%): shorter text mostly **drains sentiment to
`neutral`**. The model is just as self-consistent on a headline as on the full article,
so its sample agreement gives no warning that context is missing.

This is what the rule "narrative only from full text" ([ADR 0020](decisions/0020-feature-definitions-summary-rule-timing.md))
now rests on, and it says how much context a news-reading agent needs.

## Setup

| | |
| --- | --- |
| Articles | All **165** news articles in the corpus with full text and a vendor summary (Finnhub, 10 stocks, Jun–Nov 2026) |
| Conditions | `headline` (76 characters on average), `summary` (headline + vendor summary, 282), `lead1500` (headline + first 1,500 characters, 1,555), `full` (the cleaned article, up to 6,000; 4,184 on average) |
| Measured | The pipeline's own `event`, `fact`, `crowd` and `relevance` specialists on the news route: same prompts (`agents-v4`), GPT-OSS-120B, temperature 0, 3 samples, the same quote check |
| Compared | Each shorter condition against `full`, per field: agreement, Cohen's kappa, and a 95% bootstrap interval over articles. Also direction reversals (positive ↔ negative), absolute tone difference, and the samples' own agreement within each condition. |
| Cost | $1.81 (full-text answers were cached from the corpus run) |
| Reproduce | `python scripts/context_experiment.py run`, then `report`. Code: `src/market_sentiment/context_experiment.py`. Labels stay in git-ignored `data/experiments/context/`. |

10 of 660 (article, condition) rows had a feature with no valid answer after retries. They
are skipped for that feature, not guessed.

## Results

### Agreement with the full-text labels

| Field | Headline | Summary | First 1,500 chars |
| --- | --- | --- | --- |
| event type | 66% (κ 0.54) | 70% (κ 0.59) | **88%** (κ 0.83) |
| **direction** | **55%** (κ 0.39) [48–63%] | **63%** (κ 0.48) [55–70%] | **81%** (κ 0.73) [75–86%] |
| magnitude | 55% (κ 0.26) | 58% (κ 0.33) | 74% (κ 0.59) |
| orientation | 65% (κ 0.42) | 68% (κ 0.44) | 84% (κ 0.71) |
| claim status | 43% (κ 0.25) | 53% (κ 0.36) | 67% (κ 0.52) |
| hedging | 71% (κ 0.10) | 67% (κ −0.01) | 81% (κ 0.43) |
| crowd emotion | 63% (κ 0.47) | 70% (κ 0.57) | 78% (κ 0.67) |
| relevance | 71% (κ 0.58) | 70% (κ 0.57) | 81% (κ 0.73) |
| stance | 73% (κ 0.41) | 76% (κ 0.47) | 85% (κ 0.68) |
| mean absolute tone difference (tone on −1 to +1) | 0.34 [0.28–0.39] | 0.32 [0.26–0.38] | 0.17 [0.13–0.22] |
| direction reversals | 1.9% | 2.5% | 1.2% |
| samples' own agreement | 0.936 | 0.938 | 0.934 (full text: 0.944) |

Brackets are 95% bootstrap intervals over articles. The headline-only figure for
`hedging` looks high (71%) but has κ ≈ 0.1: most articles are `none` either way, so raw
agreement flatters it.

```mermaid
xychart-beta
  title "Direction label agrees with full text (%)"
  x-axis ["headline", "summary", "first 1,500 chars"]
  y-axis "agreement %" 0 --> 100
  bar [55, 63, 81]
```

### Less text drains sentiment; it rarely reverses it

What full-text **direction** becomes on the summary:

| Full text → summary | Articles |
| --- | --- |
| positive → positive | 43 |
| **positive → neutral** | **22** |
| negative → negative | 19 |
| **negative → neutral** | **16** |
| neutral → neutral | 30 |
| mixed → positive / neutral | 5 / 4 |

The headline shows the same pattern, more strongly: 29 positive and 18 negative articles
become `neutral`.

**Relevance drops a level:** 21 (summary) and 28 (headline) articles that are `secondary`
in full text become passing `mention`s. A ticker that only appears deeper in the
article disappears from a short input.

### The longer the article, the more a short input loses

Direction agreement with full text, by article length:

| Article length | Headline | Summary | First 1,500 chars |
| --- | --- | --- | --- |
| short (< 2,000 chars, n = 22) | 86% | 86% | 95% |
| medium (2,000–5,000, n = 103) | 56% | 62% | 80% |
| long (5,000+, n = 37) | **35%** | **50%** | 76% |

### Confidence doesn't warn you

The 3 samples agree with each other just as much on a 76-character headline (0.936) as on
the full text (0.944). Shorter input produces **different** answers, not **less certain**
ones. Sample agreement can't tell you that the model lacked context; only comparing with
more text, or with people, can.

## What it means for the pipeline

- **Narrative from summaries would be wrong about a third of the time**, and wrong in one
  direction: toward neutral. Scoring summary-only news (54% of the free news) for tone
  would have shrunk every stock's sentiment toward zero, by an amount that depends on how
  much of its news was paywalled. Hence the rule: summaries are not scored for tone.
- **Summaries are noisy for event type and relevance too** (about 70% agreement). The rule
  keeps them for event detection and relevance, because counting that an event happened
  needs less than measuring its tone. Their relevance labels are still the less
  reliable kind, and `summary_document_count` is reported so they can be weighed or
  dropped downstream.
- **The opening 1,500 characters keep most of the signal** (81–88% agreement on direction
  and event type) at about a third of the input. That makes a shorter reading limit a
  cheaper option, if hand labels show the remaining differences are mostly noise.
- **A shorter text isn't a confidence problem.** Agreement-based quality flags
  (`label_agreement_mean`, `low_agreement_share`) don't catch it. Text length and kind
  must be tracked explicitly, as `text_kind` now is.

## Limits

- **Sensitivity, not accuracy.** Agreement with full text is not agreement with the
  truth: full-text labels can be wrong too. Hand labels on some of these articles (the
  `eval/` workflow) will show which condition is closest to a person.
- **One model and one prompt set** (GPT-OSS-120B, `agents-v4`). Other models may need more
  or less context.
- **One vendor and mostly one publisher:** 148 of 165 articles came through Yahoo.
  Finnhub summaries are short; richer abstracts might do better.
- **Replay text:** both the summary and the article were fetched months later, so
  neither is cleaner in time.
