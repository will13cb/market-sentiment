# Evaluation set: labelling guide

The hand-labelled set is how we learn whether the agents' labels are right, not just
consistent. Prompts and models are tuned against these labels, **never against returns**
([weighing.md, section 7](../docs/weighing.md#7-two-feedback-loops-kept-separate)).

## Workflow

1. Draw the sample (stratified by stock, source type and full/summary text, deterministic).
   The real corpus contains licensed text, so the sheet goes under the git-ignored `data/`:

   ```bash
   python scripts/sample_eval_set.py --documents data/archive/*/*/documents*.jsonl \
     --max 150 --output data/eval/labels.template.jsonl
   ```

2. Copy it to `data/eval/labels.jsonl` and fill in `labels` for each line, **without looking
   at the agents' output first**. Leave a field `null` if you can't decide; it is then skipped.
3. Split: lines whose `split` is `tune` may be used to fix prompts; `held_out` lines are only
   for the final check.
4. Run the pipeline on the same documents, then compare:

   ```bash
   python scripts/agreement_report.py --labels data/eval/labels.jsonl --runs data/runs/*/ \
     --store data/store.sqlite
   ```

5. **Ablation** (is the specialist split worth its cost?): the same labels against one
   combined call per document, the Loughran–McDonald dictionary (download the Master
   Dictionary CSV yourself into `data/lm/`; free for academic use, never committed) and,
   with `transformers` installed, FinBERT:

   ```bash
   python scripts/ablation.py --labels data/eval/labels.jsonl \
     --documents data/archive/*/*/documents*.jsonl --methods specialists combined lm \
     --lm-dictionary data/lm/Loughran-McDonald_MasterDictionary.csv
   ```

   It reports accuracy and macro-F1 per field and LLM calls and cost per document, and
   refuses to run until some lines are labelled.

## Fields

One line per (document, stock). Label what the **text says about that stock**, not what you
know happened later.

| Field | Values | Guidance |
| --- | --- | --- |
| `event_type` | earnings, guidance, m_and_a, legal_regulatory, analyst, product, macro, other | The main kind of news. Results already reported are `earnings`; an outlook is `guidance`. |
| `direction` | positive, negative, mixed, neutral | What the news means for the stock as the text presents it. `mixed` when the text itself gives both sides (a beat with a weak outlook). |
| `magnitude` | small, medium, large | The size of the change **as stated**, not the likely price move. A few percent is small or medium; a guidance cut, a large probe or a big beat is large. |
| `orientation` | reported, forward_looking, none | Past results or events, or expectations and plans. |
| `claim_status` | confirmed_fact, attributed_report, rumor, opinion | Official numbers or announcements are `confirmed_fact`; "people familiar with the matter" is `rumor`; a post's own view is `opinion`. |
| `hedging` | none, some, heavy | "may", "could", "reportedly" is `some`; mostly conditional is `heavy`. |
| `emotion` | fear, greed, hype, anger, optimism, neutral, mixed | Social posts and news tone only; leave `null` for filings. |
| `intensity` | low, medium, high | Strength of that emotion. |
| `sarcasm` | true, false | True if the text means the opposite of what it literally says about the stock. |
| `relevance` | primary, secondary, mention | `mention` if the stock is only named in passing. |
| `stance` | bullish, bearish, neutral, mixed | The **author's** own stance. A journalist reporting facts is `neutral`. |
| `manipulation` | none, instructions_to_ai, promotion_spam | An author's own opinion, hype and emojis are `none`. Spam needs links, paid promotion or calls on others to buy together. |
| `story_key` | any short string | Give documents about the same underlying event the same key, per stock (for example `aapl-q4-results`). The report compares this with the grouping agent. |

## Ambiguous cases

- If two values both fit, pick the one a careful reader would defend first, and add a note.
  Notes are kept; disagreements with the agents are worth reading, not just counting.
- Don't let the agents' answers or later prices change a label after the fact. If a label was
  wrong, fix it and record why in `notes`.
- A document that only names the stock in a list: `relevance: mention`, other fields `null`.
