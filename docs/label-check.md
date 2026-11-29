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

## After the owner's verdicts (2026-11-29)

The owner judged the 44 disagreements on the fields that feed EDMP features (Claude
suggested a verdict for each, with the text both models read; the owner agreed). Where the
two models agreed, both are counted as right: that part is **not** checked. Five items were
SEC placeholder pages, not filings (below), and are left out.

| Field | n | Workflow (GPT-OSS) | Opus 4.5 |
| --- | --- | --- | --- |
| event.direction | 45 | 0.87 | 0.98 |
| relevance.stance | 44 | 0.95 | 0.86 |
| fact.claim_status | 35 | 0.91 | 0.86 |
| policy_stance.stance | 10 | 0.90 | 0.90 |
| management.guidance | 9 | **0.56** | 1.00 |
| qa_pressure.skepticism | 10 | **0.40** | 1.00 |

- **Usable as is:** direction, author stance, claim status and Fed stance. Opus is better on
  direction (it doesn't read neutral items as positive); the workflow is better on author
  stance (Opus calls a company's own press release neutral, though the prompt asks for the
  author's stance) and on claim status in news.
- **Not reliable yet:** management guidance (the workflow says "none" when guidance was
  given, 4 of 5 times) and Q&A skepticism (it overstates: medium where the question is
  routine, 5 of 6 times). The features built on them (`management_guidance_counts`,
  `qa_pressure_mean`) should be read with this in mind; a prompt fix is the next step.
- **Found by the check:** 28 of 66 filings in the archive were the EDGAR viewer's
  placeholder page ("Please enable JavaScript…"), not the filing, and had been scored.
  Fixed in the collector and rescored (see poc-report.md).

**Findings before the verdicts (model vs model):**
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
