# Label check against a stronger model

Consistency is not correctness: the workflow's labels agree with themselves (84% unanimous
across 3 samples), but nothing had checked them against a better judge. Here, Claude Opus
4.5 on Bedrock relabels a sample with the **same specialists, prompts and schemas**, one
sample at temperature 0; only the model changes (`scripts/label_check.py`). Opus is a
reference, not ground truth: the owner adjudicates the disagreements, and those verdicts are
the hand labels.

**Sample:** 60 (document, stock) pairs from run `poc-v2`, 10 per stratum, deterministic by a
hash of the document id; 491 labels compared. Cost $2.90. Opus added keys of its own
("reasoning", "analysis_notes") that the strict schemas reject; for this check only they are
dropped before validation (4 labels still had no valid answer).

## Agreement (2026-11-29)

| Field | n | Agreement | | Field | n | Agreement |
| --- | --- | --- | --- | --- | --- | --- |
| relevance.relevance | 49 | 0.92 | | crowd.emotion | 9 | 0.67 |
| event.direction | 50 | 0.84 | | management.tone | 9 | 1.00 |
| event.orientation | 50 | 0.84 | | management.guidance | 9 | 0.44 |
| relevance.stance | 49 | 0.84 | | qa_pressure.skepticism | 10 | 0.40 |
| event.event_type | 50 | 0.76 | | qa_pressure.topic | 10 | 0.70 |
| event.magnitude | 50 | 0.76 | | policy_stance.stance | 10 | 0.80 |
| fact.hedging | 40 | 0.78 | | policy_stance.magnitude | 10 | 0.40 |
| fact.claim_status | 40 | 0.63 | | policy_guidance.path | 10 | 0.80 |
| | | | | policy_focus.focus | 9 | 1.00 |

By stratum: filings 0.86, call prepared remarks 0.85, news with full text 0.78, news
summaries 0.74, Fed sections 0.71, call Q&A 0.71.

**Findings (to be confirmed by the owner's verdicts):**
- **Direction is mostly safe.** 8 disagreements in 50, and only 1 is a real flip (positive
  vs negative); the others are positive vs neutral or mixed.
- **The workflow leans positive and intense.** When the two disagree, GPT-OSS is usually the
  more bullish or stronger one: stance bullish where Opus says neutral (7), magnitude large
  where Opus says medium or small (7), Q&A skepticism medium where Opus says low (5).
- **Claim status is the weakest label** (0.63): confirmed fact vs opinion, both ways. It
  feeds the fact-perception gap, so that feature carries this uncertainty.
- **Small-n fields** (Fed, management, Q&A: about 10 each) only show where to look.
- **Unanimous is not right:** 68 of the 108 disagreements are on labels where all three
  GPT-OSS samples agreed. Self-agreement is not a substitute for a check like this.

The per-item sheet with both quotes (`data/eval/label_check/to_validate.md`, 44 items on the
fields that feed EDMP features) stays in the git-ignored `data/` because it quotes
licensed text.
