# Design

**Living document.** It describes the system as it is now; what comes next is in
[roadmap.md](roadmap.md). Why each choice was made is
recorded in the [decision records](decisions/README.md); add a new record when a
decision changes, and update this page to match.

Last updated: 2026-11-28 · prompts `agents-v4` · rules `rules-6` · snapshot schema `agents-5` · macro snapshot `macro-2`

## 1. Purpose and scope

Measure **market sentiment for individual US stocks** from timestamped text: news,
company filings, earnings-call transcripts and Reddit-style posts. Federal Reserve text is
measured by its own branch into a separate **macro snapshot**, which is not mixed into
stock snapshots ([ADR 0018](decisions/0018-fed-and-transcript-subgraphs.md)). The output is a per-stock **snapshot of many
features** at a cutoff time, for later use as model inputs in EDMP. The output is not a
single tone score.

In scope: measuring what texts say, linking them into stories, comparing facts with
perception, tracking change over time and estimating how much of the picture the
analysed texts cover.

Out of scope for the scoring pipeline: fetching data (collectors are separate commands,
section 9) and loading into EDMP (a separate loader,
[ADR 0017](decisions/0017-edmp-connection.md)), ETFs and broad macro ([later-etfs-and-macro.md](later-etfs-and-macro.md)), deciding how much each feature
predicts returns ([weighing.md](weighing.md)).

## 2. Principles

0. **A workflow of specialists, not autonomous agents.** The graph is fixed. Each LLM
   call answers one closed question about one text and returns labels plus a quote; no
   agent uses tools, plans, keeps memory or talks to another. That is the
   *parallelization* / *orchestrator-workers* pattern, chosen because a measuring
   instrument must be checkable, cacheable and comparable
   ([ADR 0019](decisions/0019-workflow-not-autonomous-agents.md)). Whether the split into
   specialists beats one combined call is an open, testable question (the ablation
   harness, once hand labels exist).

1. **Code only where code is better.** Reading is the model's job: labels, quotes, which
   documents form a story, whether a text is manipulative. Code handles facts (shared
   event IDs, identical text), arithmetic (averages, differences, statistics), fixed
   guards and cost limits, all in `rules.py` and `analytics.py`. A code filter must never
   decide what the model is allowed to read
   ([ADR 0002](decisions/0002-llms-label-code-decides.md),
   [ADR 0012](decisions/0012-grouping-agent-and-integrity-specialist.md)).
2. **No stored reasons.** Outputs reject extra fields, so no model-written rationale is
   kept or passed to a later step. Quotes are checked against the text. This is a
   precaution: whether stored reasons steer later choices is an open research question
   ([inputs.md, rule 2](inputs.md#5-rules-that-keep-the-features-honest)).
3. **Point in time.** A document counts only once it is available
   (`max(published_at, observed_at)`) inside `(as_of - window, as_of]`. Change over
   time reads only earlier snapshots.
4. **Order must not matter, and noise must be told apart from order.** Questions whose
   answer could depend on presentation order are asked in both orders, several times each.
   If the orders disagree, the result is withheld, and the disagreement is classified as an
   order effect or as sampling noise
   ([ADR 0007](decisions/0007-ask-order-sensitive-questions-both-ways.md),
   [ADR 0013](decisions/0013-repeated-samples-and-temperature.md)).
5. **One bad answer doesn't stop the day.** A step that gives no valid answer after
   retries is quarantined with its error, and the run continues
   ([ADR 0014](decisions/0014-quarantine-policy.md)). Running out of budget still stops it.
6. **Missing is not neutral.** No coverage gives empty statistics and an explicit
   sufficiency flag, never a made-up zero.
7. **Reproducible and capped.** Every LLM answer is cached, so a rerun gives the same
   answers. Spend is capped across all runs against one store
   ([ADR 0004](decisions/0004-sqlite-store.md)).

## 3. Architecture

**The system.** Ingestion, measurement, the event agents and the EDMP load are separate
programs joined by files: each can be rerun alone, and only the measurement workflow and
the event agents call an LLM.

| Program | Does | Reads | Writes |
| --- | --- | --- | --- |
| `market-sentiment-collect` | Fetches documents, no LLM | SEC, Fed, Finnhub, transcripts, Reddit | `archive` branch (public), private S3 (licensed) |
| `market-sentiment-archive pull` | Brings the archive here; the latest copy of a document ID wins | both archives | `data/archive/` |
| `market-sentiment` | **Measurement workflow** (below): fixed graph, no tools | documents, known events | measurements, stories, snapshots per cutoff |
| `market-sentiment-events` | **Event agents**: analyst → verifier → critic loop with tools, taxonomy steward ([ADR 0022](decisions/0022-event-intelligence-agent-layer.md)) | a scoring run, the archive | event records, registry, event features |
| `market-sentiment-load-edmp` | Loads Fed, stock, ETF-rollup and event features ([edmp-inputs.md](edmp-inputs.md)) | a run folder | EDMP PostgreSQL tables and views |
| `scripts/label_check.py` | Relabels a sample with a stronger model; the owner adjudicates ([label-check.md](label-check.md)) | a run, the archive | `data/eval/label_check/` |

```mermaid
flowchart LR
    collect["collect<br/>(no LLM)"] --> archives[("archive branch +<br/>private S3")]
    archives --> pull["archive pull"] --> wf["measurement workflow<br/>(fixed graph)"]
    wf --> snaps["snapshots"] --> ev["event agents<br/>(tool use, critic loop)"]
    snaps & ev --> load["load-edmp<br/>+ ETF rollup"] --> edmp[("EDMP")]
    wf -.-> check["label check"]
```

**The measurement workflow:**

```mermaid
flowchart TB
    input[/"documents.jsonl + events.jsonl"/] --> prepare["prepare (code)<br/>validate, deduplicate, cutoff window"]
    prepare -- "news docs" --> news
    prepare -- "filing docs" --> filing
    prepare -- "social docs" --> social
    prepare -- "transcript sections" --> tp & tq
    prepare -- "Fed docs (symbol FED)" --> fed
    subgraph news["news subgraph"]
        n1["event"] & n2["fact"] & n3["crowd"] & n4["relevance"] & n5["integrity"] --> nv["validate (code)"]
    end
    subgraph filing["filing subgraph"]
        f1["event"] & f2["fact"] & f4["relevance"] --> fv["validate (code)"]
    end
    subgraph social["social subgraph"]
        s1["event"] & s2["fact"] & s3["crowd"] & s4["relevance"] & s5["integrity"] --> sv["validate (code)"]
    end
    subgraph tp["transcript_prepared subgraph"]
        p1["event"] & p2["fact"] & p3["relevance"] & p4["management"] --> pv["validate (code)"]
    end
    subgraph tq["transcript_qa subgraph"]
        q1["event"] & q2["fact"] & q3["relevance"] & q4["qa_pressure"] --> qv["validate (code)"]
    end
    subgraph fed["fed subgraph (macro branch)"]
        d1["policy_stance"] & d2["policy_focus"] & d3["policy_guidance"] --> dv["validate (code)"]
    end
    news & filing & social & tp & tq --> plan["plan_grouping (code)<br/>one block per stock,<br/>known same-story pairs"]
    fed -. "macro measurements:<br/>no stories, no relations" .-> snap
    plan --> group["group_stories (LLM, both orders)<br/>which documents form each story"]
    group --> build["build_stories (code)<br/>stories from the agreed grouping"]
    build --> relate["relate (LLM, both orders)"]
    relate --> snap["build_snapshots (code)<br/>features, fact vs perception,<br/>change over time, coverage"]
    store[("SQLite store<br/>cache, spend, history")] -.-> snap
    snap --> read["read (LLM, both orders)"]
    read --> fin["finalize (code)"]
    fin --> out[/"measurements, groupings, stories, relations,<br/>snapshots, macro measurements, macro snapshots"/]
```

The same workflow in five plain stages, what each agent is asked, and how to follow one
story through every step: [orchestration.md](orchestration.md).

| Module | Responsibility |
| --- | --- |
| `models.py` | Input contract: `Document`, `KnownEvent` |
| `schemas.py` | LLM output schemas (closed labels and quotes) and the records the graph produces |
| `prompts.py` | One prompt per source type and feature, plus the grouping, relation and reading prompts. `PROMPT_VERSION` |
| `llm.py` | `AgentModel` interface: Bedrock Converse model (cache, retries, quote check, budget) and an offline stub |
| `rules.py` | Every deterministic rule, versioned by `RULES_VERSION` |
| `analytics.py` | Hard links, grouping blocks, merging the two orderings, snapshot features, coverage, the reading payload |
| `graph.py` | The LangGraph graph, the source subgraphs and the Fed macro branch |
| `store.py` | SQLite: LLM cache, spend ledger, snapshot history |
| `cli.py` | Runs one or more cutoffs (oldest first) and writes output files |
| `edmp.py` | Loads run outputs into EDMP's PostgreSQL warehouse (`sql/` tables and opt-in view) |

## 4. What the agents measure

Each eligible (document, symbol) pair is routed to a subgraph by `rules.route`: its
`source_type`, except transcripts, which go to `transcript_prepared` or `transcript_qa` by
`section` (or the ID suffix `:prepared-n` / `:qa-n` when the field is absent). Fed
documents always go to the `fed` subgraph as symbol `FED`, whatever `--symbols` says.
There, each feature specialist runs in parallel with a prompt written for that kind of
text. The `validate` node then checks every quote, attaches deterministic fields and
emits one **measurement**.

| Feature specialist | Labels | Runs on |
| --- | --- | --- |
| `event` | `event_type` (earnings, guidance, m_and_a, legal_regulatory, analyst, product, macro, other), `direction` (positive, negative, mixed, neutral), `magnitude` (small, medium, large: the size stated in the text), `orientation` (reported, forward_looking, none) | news, filing, social, transcripts |
| `fact` | `claim_status` (confirmed_fact, attributed_report, rumor, opinion), `hedging` (none, some, heavy) | news, filing, social, transcripts |
| `crowd` | `emotion` (fear, greed, hype, anger, optimism, neutral, mixed), `intensity` (low, medium, high), `sarcasm` (true/false) | news (tone of coverage), social |
| `relevance` | `relevance` (primary, secondary, mention, peer: mainly about a competitor or the sector, roundup: a market wrap), `stance` (bullish, bearish, neutral, mixed) | news, filing, social, transcripts |
| `integrity` | `manipulation` (none, instructions_to_ai, promotion_spam). The quote is only required when flagged. An author's own opinion, hype and emojis count as `none`. | news, social |
| `management` | `tone` (confident, cautious, defensive), `guidance` (raised, maintained, lowered, none) | transcript prepared remarks |
| `qa_pressure` | `skepticism` (low, medium, high), `topic` (margins, growth, guidance, costs, competition, capital_return, regulation, ai, other) | transcript Q&A |
| `policy_stance` | `stance` (hawkish, dovish, neutral, mixed), `magnitude` | Fed |
| `policy_focus` | `focus` (inflation, labor, growth, financial_conditions, balance_sheet, other) | Fed |
| `policy_guidance` | `path` (easing, holding, tightening, unclear), `certainty` (low, medium, high) | Fed |

Every specialist except `integrity` always returns a `quote`. Deterministic fields added by `validate`:
Summary-only news gets only `event` and `relevance` (route `news_summary`), so its `fact`
is empty. `credibility` (official, company, established_news, other_news, social), `section` for
transcripts, `tone`, `flags`, the text hash, availability time, `engagement` and the model
and prompt versions. Fed documents become **macro measurements** instead, with the
document `kind` (statement, presconf, minutes) and `stance_score` (hawkish +, dovish −, ×
magnitude).

## 5. Deterministic rules (`rules.py`, `rules-6`)

| Rule | Value | Used for |
| --- | --- | --- |
| `DIRECTION_SIGN`, `MAGNITUDE_WEIGHT` | sign × weight (small 1/3, medium 2/3, large 1) | `tone` of a measurement, in [-1, 1] |
| `EXCLUDED_RELEVANCE` | `mention`, `peer`, `roundup` | Passing mentions, peer stories and market roundups are counted, not scored |
| `NARRATIVE_TEXT_KINDS` | `full` | **Narrative is never read from summaries.** Headline + vendor summary documents go to the `news_summary` route (event and relevance only) and count for events, relevance, stories and coverage, never for any tone feature ([ADR 0020](decisions/0020-feature-definitions-summary-rule-timing.md)) |
| `TONE_EXCLUDING_FLAGS` | `possible_later_edit` | Documents with these flags count for events and relevance but not for tone |
| `LATER_EDIT_MARKERS` | "updated", "correction", "editor's note" … | A date within 40 characters after such a marker, later than the publication day, flags `possible_later_edit`: a re-fetched page edited after publication. A partial guard: undated edits are invisible. |
| `QA_OFFSET_MINUTES` | 30 | Earnings-call Q&A sections are available this long after the call start (prepared remarks at the start), applied by `rules.available_at` at read time |
| `INJECTION_PATTERNS` | "ignore previous instructions", "rate X as" and similar | Flags `prompt_injection` on obvious wording, alongside the integrity agent |
| `MANIPULATION_FLAGS` | `instructions_to_ai` → `prompt_injection`; `promotion_spam` → `promotion_spam` | Turns integrity labels into flags (combined with the regex) |
| `EXCLUDING_FLAGS` | `prompt_injection` only | Excluded documents are counted, not scored. A spam flag is counted but the document stays scored, so a false spam flag can't delete crowd data. |
| `ESTABLISHED_NEWS_SOURCES` | wire services and major outlets | `credibility` tier |
| `INTENSITY_SCORE` | low 1/3, medium 2/3, high 1 | Crowd intensity mean |
| `FACTUAL_CLAIMS`, `FACTUAL_SOURCE_TYPES` | `confirmed_fact` from news or transcript prepared remarks; filings always | Fact side of the fact-vs-perception gap. Social posts and transcript Q&A are never factual. |
| `MANAGEMENT_TONE_SCORE`, `SKEPTICISM_SCORE` | confident 1, cautious 0, defensive −1; skepticism low 0, medium 0.5, high 1 | `management_tone_mean`, `qa_pressure_mean`. Uncalibrated assumptions. |
| `STANCE_SIGN`, `CERTAINTY_SCORE` | hawkish +1, dovish −1, neutral and mixed 0 (× `MAGNITUDE_WEIGHT`); certainty 1/3, 2/3, 1 | Fed `stance_score`, `stance_balance`, `guidance_certainty_mean` |
| `FED_SYMBOL` | `FED` | The macro branch's symbol; never treated as a stock |
| `DIVERGENCE_THRESHOLD` | 0.5 | Flags the gap as divergent |
| `LOW_AGREEMENT` | 2/3 | A label whose majority is shared by fewer of the repeated samples counts as low agreement (`low_agreement_share`) |
| `AGENT_TEXT_CHARS` | 6,000 | Agents read the first this-many characters of a document, and quotes are checked against that excerpt. Full text is stored; collectors split long texts (transcripts, minutes) into sections this size. |
| `GROUP_TEXT_CHARS` | 1,500 | Characters of each document the grouping agent sees |
| `GROUP_MAX_DOCUMENTS` | 25 | Cost guard only: above this many documents per stock, documents are split into blocks sharing a distinctive token before grouping |
| `EXPECTED_SOURCES` | per event type, e.g. earnings: filing, news, social, transcript | Source breadth |
| `SUFFICIENCY` | ≥ 3 documents; known-event coverage, story coverage and breadth ≥ 0.5 | The sufficiency flag. **Uncalibrated assumptions**, chosen in advance, not fitted. |

Change any value, and bump `RULES_VERSION`. Snapshot history only compares snapshots
computed under the same rules, prompts, model and window.

## 6. Stories, relations and coverage

**Story grouping: the grouping agent decides**
([ADR 0012](decisions/0012-grouping-agent-and-integrity-specialist.md)). For each stock:

1. **Code supplies the facts, and collapses them.** Documents that share an event ID or
   have identical text are one story by definition, so they become **one unit** before the
   agent sees them (the earliest stands for the rest, marked with how many it represents).
   An earnings call's 11 sections plus its press release are one unit, not 12 documents.
   That halves the work in an earnings week and removes the main cause of failed and
   order-unstable groupings (audit finding, run 6).
2. **The grouping agent** sorts the stock's units into stories. A document that touches
   several stories goes with the one it is mainly about. It is asked in two opposite
   orders, `--samples` times each. Its answer is checked: no unknown or repeated ids, no
   empty group. **An id it leaves out is added back as a single-document story**
   (`repaired: true` in `groupings.jsonl`) instead of failing the whole grouping. Code
   then expands units back to their documents.
3. **Code merges the two answers.** If they match, that is the grouping. If not, documents
   stay together only where both answers put them together (`stable: false`).
4. **Cost guard only:** above `GROUP_MAX_DOCUMENTS` (25) documents per stock, documents are
   split into blocks that share a distinctive token (a number or a capitalised name) and
   each block is grouped separately.

Every grouping, with both answers and the final result, is written to `groupings.jsonl`.

**Relations** (LLM, plus code for identical copies). Each later member is compared with
the anchor: `confirms`, `contradicts`, `adds_new`, `repeats`, `unrelated`. An identical
copy is labelled `repeats` by code, without a model call. Otherwise the model is asked
twice, with the two texts in swapped positions. Disagreement gives `uncertain`.

**Coverage** answers "are these documents enough to say something?":

| Measure | How it is computed |
| --- | --- |
| Known-event coverage | Share of known events (from `events.jsonl`) in the window that at least one scored document links to by `event_ids`. Checkable against official records. |
| Story-count estimate | Chapman capture–recapture, with professional sources (news and filings) and social posts as the two captures. Gives the estimated total number of stories, a 95% range, and observed ÷ estimated. **It assumes independent captures, which social media reacting to news violates, so treat it as rough.** |
| Source breadth | Per story, the share of `EXPECTED_SOURCES` present, averaged over stories |
| Sufficiency | False if there are fewer than 3 documents or any measure that could be computed falls below 0.5. Reasons are listed. A measure that can't be computed neither passes nor fails. The thresholds are uncalibrated assumptions: tune them against the hand-labelled set or outcomes, and bump `RULES_VERSION` when they change. |

## 7. Snapshot output (`agents-4`)

One snapshot per requested symbol and cutoff, in `snapshots.jsonl`:

| Field | Meaning |
| --- | --- |
| `schema_version`, `symbol`, `as_of`, `window_hours`, `model` | Identity of the snapshot |
| `document_count`, `mention_only_count`, `flagged_count`, `promotion_flagged_count`, `story_count` | Scored documents, passing mentions, documents excluded for prompt injection, scored documents flagged as promotion spam, stories |
| `summary_document_count`, `later_edit_flagged_count` | Scored documents that count for events and relevance but not tone: summary-only news, and pages flagged `possible_later_edit` |
| `news_available_count` | The vendor's own count of items for this stock in the window (from the news index, `--news-index`), so attention isn't measured on the capped sample that was collected. Empty without an index. `document_count_change` and `attention_change` are sample-limited. |
| `peer_count`, `roundup_count`, `off_target_news_share` | Documents judged to be mainly about a peer, or market roundups (counted, not scored), and the share of this stock's news that isn't primary or secondary: a measure of how noisy the vendor's ticker tags are |
| `tone_mean`, `tone_std` | **Story-weighted:** mean and spread of story tones, each story once (a story's tone is the mean of its full-text members). An 11-section earnings call is one story, not eleven votes. |
| `tone_mean_documents` | The previous, document-weighted mean, kept for comparison |
| `source_tone` | Mean tone per source: `news`, `filing`, `call_prepared`, `call_qa`, `social` |
| `event_type_counts`, `event_type_tone` | Count and mean tone per event type: the buckets the weighing model learns from |
| `claim_status_shares`, `heavy_hedging_share` | How factual and how hedged the coverage is |
| `social_document_count`, `social_engagement` | Retail attention |
| `crowd_emotion_counts`, `crowd_intensity_mean`, `sarcasm_share`, `stance_agreement` | Crowd mood (social posts). Agreement is the share holding the majority stance. |
| `transcript_document_count`, `management_tone_counts`, `management_guidance_counts`, `management_tone_mean` | Earnings-call sections scored, and how management presented the business in prepared remarks |
| `qa_pressure_mean`, `qa_topic_counts` | How hard analysts pushed in Q&A (0 low to 1 high), and on which topics |
| `retail_news_gap` | Social tone minus news tone; empty unless both exist |
| `factual_tone`, `perceived_tone`, `fact_perception_gap`, `fact_perception_divergent` | Fact vs perception across sources: factual = filings and confirmed facts from news and prepared remarks; perceived = everything else. **Depends on the source mix** (filings and prepared remarks are promotional by design), so not a signal on its own: prefer the within-source gaps. |
| `news_fact_framing_gap` | Within news: tone of framing, opinion and rumour minus tone of confirmed facts |
| `call_prepared_qa_gap` | Within an earnings call: Q&A tone minus prepared-remarks tone (analysts vs management) |
| `previous_as_of`, `tone_change`, `document_count_change`, `attention_change`, `new_event_types` | Change against the latest earlier snapshot computed the same way. Empty when there is none. |
| `coverage` | The coverage measures above: `known_events_in_window`, `known_event_coverage`, `observed_stories`, `estimated_total_stories`, `estimated_total_low`, `estimated_total_high`, `story_coverage_estimate`, `source_breadth`, `sufficient`, `insufficient_reasons`, `rules_version` |
| `replay_share` | Share of this stock's measurements from `replay` documents (fetched later for a past window, `observed_at = published_at`). Above 0, the snapshot demonstrates the system but is not backtest evidence ([ADR 0016](decisions/0016-replay-data-and-storage-split.md)). |
| `quarantined_count` | Steps for this stock quarantined in the run (documents not measured, failed groupings, relations or readings), listed in `quarantine.jsonl` |
| `label_agreement_mean`, `low_agreement_share` | Mean share of repeated samples agreeing with each majority label, and the share of measurements with any label below `LOW_AGREEMENT` |
| `reading_order_check` | `stable`, `order_effect`, `noise` or `undetermined` for the reading (see section 8) |
| `reading`, `reading_order_stable` | The reading agent's `direction`, `confidence` and `key_driver_story_ids`. It sees numbers and labels only, never text. It is withheld (empty) when two orderings disagree. |

The run also writes `measurements.jsonl`, `groupings.jsonl`, `stories.jsonl` and
`relations.jsonl`, so every snapshot can be traced to its documents and quotes.

**Macro snapshot (`macro-1`)**, in `macro_snapshots.jsonl` when Fed documents are in the
window, traced to `macro_measurements.jsonl`. It describes what the Fed's own texts say,
and is deliberately not mapped onto stocks (how a Fed stance affects a stock is a research
question, see [later-etfs-and-macro.md](later-etfs-and-macro.md)):

| Field | Meaning |
| --- | --- |
| `schema_version`, `symbol` (`FED`), `as_of`, `window_hours`, `model`, `rules_version` | Identity |
| `document_count`, `meetings` | Fed sections measured, and the FOMC meeting event IDs they belong to |
| `stance_counts`, `stance_balance`, `stance_balance_sections` | Stance labels; the balance in [−1, 1] (hawkish +) as the **mean of the per-kind means**, so statement, press conference and minutes count equally; and the section-weighted mean, which the press conference's many sections dominate |
| `stance_balance_by_kind`, `statement_presser_gap` | The balance per document kind, and press conference minus statement: did the Chair sound more hawkish or more dovish than the Committee's statement? |
| `focus_counts`, `guidance_counts`, `guidance_certainty_mean` | Main concern, the signalled path and how firmly it is signalled |
| `previous_as_of`, `stance_change` | Change against the latest earlier macro snapshot computed the same way |
| `replay_share`, `label_agreement_mean`, `quarantined_count` | As for stock snapshots |

## 8. Models, samples, cost and storage

- **Model:** `openai.gpt-oss-120b-1:0` on Bedrock (Converse API), about $0.15 / $0.60
  per million tokens ([ADR 0005](decisions/0005-gpt-oss-120b-default.md)). It can be
  switched per run with `--model`. The label-quality reference is Claude Opus 4.5, at about
  35x the price, used only by the label check
  ([ADR 0023](decisions/0023-opus-as-label-reference.md), [label-check.md](label-check.md)).
- **Samples and temperature** ([ADR 0013](decisions/0013-repeated-samples-and-temperature.md)):
  every question is asked `--samples` times (default 3) at `--temperature` (default 0).
  - Each label is the majority answer, and `agreement` records how many samples gave it.
  - Order-sensitive questions get `--samples` answers per order and an `order_check`:
    `stable` (the orders' majorities agree), `order_effect` (they disagree while each
    order's samples were unanimous), `noise` (they disagree and the samples disagreed too),
    or `undetermined` (one sample, so the cause can't be told).
  - Sample number and temperature are part of the cache key and of the model name that
    history compares on.
- **Quarantine** ([ADR 0014](decisions/0014-quarantine-policy.md)): a step with no valid
  answer after 3 attempts is written to `quarantine.jsonl` and skipped:
  - a document: no measurement;
  - a grouping: one story per document (`method: "failed"`);
  - a relation: `uncertain`;
  - a reading: none.

  `--strict` stops at the first failure instead. A budget stop always stops the run.
- **Calls per run:** (3–5 specialists per document and symbol, 2 per stock for grouping, 2
  per related document pair, 2 per stock reading) × `--samples`.
- **Budget:** `--budget-usd` (default $25) caps total spend recorded in the store. Before
  each call, a worst-case estimate is reserved, so parallel calls can't overshoot.
- **Tracing:** every cutoff writes `trace.jsonl` locally: node spans from a LangGraph
  callback, and one record per LLM call from the model layer with its context (stage,
  feature, stock, document, order) carried by a context variable, so parallel calls don't
  mix. No prompt or reply text is recorded. `scripts/trace_view.py` summarises it.
- **Store:** `data/store.sqlite` holds the cache (keyed by model, prompt, attempt, sample,
  temperature and prompt version), the spend ledger and snapshot history. It is git-ignored.

**Live runs** (2026-11-28, synthetic set, two days, 14 + 7 measurements). Total spend
across every run and probe so far: **$5.72** (the current store records $5.49; earlier checks were in a store that wasn't kept) of the cap ($10 then, $25 now). A full two-day run costs about
$0.03 with one sample and $0.10 with three; an identical rerun costs $0.00 from the cache.

| Run | What changed | Findings |
| --- | --- | --- |
| 1 (`agents-v1`, `rules-1`) | first live run | Quote slips stopped the run ([ADR 0009](decisions/0009-near-verbatim-quote-check.md)). A prompt-injection post was partly obeyed ([ADR 0010](decisions/0010-flag-injection-social-not-factual.md)). 1 of 6 readings was withheld as order-unstable. |
| 2 (`agents-v2`, `rules-2`) | same-story agent for linking ([ADR 0011](decisions/0011-llm-judged-story-linking.md)) | Correctly joined the sarcastic AAPL post to the earnings story and the NVDA hype post to the chip launch, and kept unrelated posts apart. Missed "Azure +34%… loading up on MSFT", which was never proposed as a candidate. **3 of 6 readings were withheld.** **Labels varied between fresh runs**: on the same text and prompt, the MSFT Reddit post went from `mixed` to `positive` and the 8-K from `medium` to `large`, moving MSFT's fact-vs-perception gap from +0.22 to +1.33. |
| 3 (`agents-v3`, `rules-3`) | grouping agent instead of candidate filters; integrity specialist ([ADR 0012](decisions/0012-grouping-agent-and-integrity-specialist.md)) | "Azure +34%… loading up on MSFT", missed in run 2, was **grouped with the Azure wire story**. The AAPL earnings story correctly gathered the filing, the wire, its copy and both Reddit reactions, the sarcastic one included. The NVDA "valuation is stretched" post was placed differently by the two orders (with the chip story, or with the valuation downgrade), so it was kept apart. The injection post was caught by both the regex and the agent. The integrity agent first **flagged the MSFT hype post as spam**; after tightening its prompt and making spam flags non-excluding, it no longer does. Full run about $0.03. |
| Probe | temperature 0 vs default, 5 samples each, 3 documents × 2 specialists | GPT-OSS accepts temperature 0. Whole answers agreed 24/30 at the default and **29/30 at temperature 0**. More consistent is not the same as right: "hype" vs "optimism" for the MSFT post is ambiguous, and temperature 0 just picks one consistently. $0.021. |
| 4 (`rules-4`, 3 samples, temperature 0) | repeated samples, order-check classification, quarantine ([ADR 0013](decisions/0013-repeated-samples-and-temperature.md), [ADR 0014](decisions/0014-quarantine-policy.md)) | **224 of 244 labels (92%) were unanimous** across samples, 20 split 2–1, none split three ways. `magnitude` was the least stable field (6 of the 20 splits). **No `order_effect` anywhere**: all 5 groupings were stable, and every disagreement on relations (3) and readings (1) was classified as `noise`. So the earlier "order-unstable" results look like sampling noise, not position bias, on this small set. Nothing quarantined. $0.10, 2m22s. |
| 5 (`agents-v4`, `rules-5`, first real text) | AAPL + FED, cutoff 2026-11-04 16:00 ET, 192-hour window: 11 call sections, 7 Fed sections, 4 news, 2 filings ([ADR 0018](decisions/0018-fed-and-transcript-subgraphs.md)) | Management `confident` in all 5 prepared sections; Q&A pressure 0.67, on costs and margins. Fact-vs-perception gap −0.62 (filings and confirmed facts more positive than everything else). 2 of 4 news items were passing mentions (`off_target_news_share` 0.5). **Fed: statement neutral (0.0), press conference hawkish (+0.67), so `statement_presser_gap` +0.67.** 95% of labels agreed across samples; reading bullish, stable in both orders. One finding fixed: the statement's `policy_focus` reply was **cut off at the 2,048-token limit** three times (GPT-OSS reasons first, and at temperature 0 a retry stops at the same place); a cut-off reply is now retried with twice the room, up to 8,192. $0.17, 1m44s. |
| 6 (full real corpus) | 10 stocks + FED, 49 daily cutoffs (Jun 18 – Nov 20), 168-hour window ([poc-report.md](poc-report.md)) | 528 stock and 54 Fed measurements; 84% of 6,000 labels unanimous; 31 steps quarantined (27 inexact quotes, partly from PDF page headers mid-sentence, now stripped by the collector; 4 large groupings). Groupings were the least order-stable (55 noise, 6 order effects of 106); 25 readings withheld. 45% of news off target; management tone at a ceiling (`confident` almost everywhere); Fed press conference more hawkish than the statement in July (+0.43) and October (+0.67). $4.87, about 80 minutes. |
| 7 (`rules-6`, `agents-5`, after the audit) | Same corpus and cutoffs, with the vendor news index ([ADR 0020](decisions/0020-feature-definitions-summary-rule-timing.md)) | Grouping failures 6 → 0; groupings stable in both orders 42% → 60%; order effects 6 → 3; the agent sorts 6.9 units instead of 14.2 documents; quarantines 31 → 25. Story-weighted tone can differ sharply from document-weighted (UNH −0.06 vs +0.48). Q&A reads less positive than prepared remarks for most stocks (`call_prepared_qa_gap` AAPL −0.77, JPM −0.67). $0.81. |

What this means: label consistency is now measured, not assumed. Correctness still isn't:
that needs the hand-labelled set (`eval/`), which is the next step.

## 9. Real data collection

[ADR 0015](decisions/0015-edgar-collector-and-archive.md). `market-sentiment-collect edgar`
fetches new 8-K filings for the stocks in `config/universe.json` and appends them to an
archive. It is standard library only, with no LLM calls and no cost.

- **Timestamps:**
  - `published_at` is the filing's "Accepted" time from its index page, stated by EDGAR in
    Eastern time and converted to UTC.
  - `observed_at` is the fetch time, which can only be recorded live. That's why collection
    runs every 2 hours on weekdays.
  - The submissions JSON's `acceptanceDateTime` is kept in provenance for comparison.
- **Documents:** the 8-K body (cover page trimmed, starting at the first "Item") and each
  `EX-99` exhibit (usually the press release), capped at 8,000 characters. Body and exhibits
  share the event ID `sec:<accession>`, so they are always one story.
- **Known events:** one per filing. Item 2.02 → earnings, 2.01 → m_and_a, otherwise other.
- **Archive:** append-only JSONL per fetch date (`raw/edgar/`, `documents/`, `events/`) and an
  accession index for deduplication. A GitHub Actions workflow (`collect-edgar`) commits it
  to the `archive` branch.
- **SEC rules:** at most 10 requests per second, and a `SEC_USER_AGENT` naming the requester
  and a contact email (a repository variable, never committed).

**The proof-of-concept corpus** adds four more collectors (Fed, Finnhub news, transcripts,
Reddit), derived windows, a private S3 archive for licensed text, replay timestamps and
run retirement. Each source runs on its own, never inside scoring. What each one fetches,
where it is stored and how its timestamps are set is in
**[data-provenance.md](data-provenance.md)**; the policy is
[ADR 0016](decisions/0016-replay-data-and-storage-split.md). `fed` and `transcript`
documents have their own subgraphs since `agents-v4`
([ADR 0018](decisions/0018-fed-and-transcript-subgraphs.md)).

## 10. Testing

- An offline suite (`pytest`) uses the keyword stub model and a fake Bedrock client. It
  covers the contract, retries, cache, budget, quote checks, linking, capture–recapture,
  the gap, change over time, order-sensitivity handling, sample majorities and order-check
  classification, quarantine at every stage, injection flags, routing, the CLI backfill,
  the EDGAR collector (recorded synthetic fixtures, no network) and the evaluation scripts.
- `scripts/check_docs.py` (CI and a Claude Code hook) fails when the docs no longer match
  the code: CLI flags, input fields, snapshot fields, rule names, graph nodes.
- The collectors (windows, Fed, news, transcripts, forum, S3 storage, retirement) are tested
  against synthetic pages shaped like the real ones and a fake S3 that refuses overwrites.
- Live runs are manual (they cost money). So far they used the synthetic set in `examples/`.

## 11. Known limitations and open questions

- Label quality is checked on 60 real pairs against Claude Opus 4.5, with the owner's
  verdicts ([label-check.md](label-check.md)): management guidance and Q&A skepticism are
  not reliable yet, and agreements between the two models are not checked.
- Even at temperature 0 with 3 samples, about 8% of labels split 2–1 (live run 4).
  Consistency is measured; correctness needs the hand-labelled set.
- A document belongs to exactly one story. A post that touches two stories is placed with
  the main one; the secondary link is lost.
- Above 25 documents per stock, the token-block cost guard can separate same-story
  documents that share no distinctive token.
- The integrity agent can over-flag (run 3 flagged a hype post as spam before the prompt
  was tightened). Only prompt injection excludes a document for that reason.
- The sufficiency thresholds are uncalibrated assumptions.
- Capture–recapture independence is violated by design (social posts react to news).
- Injection detection is a pattern list: it catches the obvious cases, not adversarial ones.
- `magnitude` relies on the model following a size rubric. Check it against hand labels.
- The real corpus (SEC, Fed, news, transcripts) is replay data: it demonstrates the system
  but isn't backtest evidence. The weighing harness is not built yet.
- EDMP's universe is 15 ETFs, so only the Fed macro snapshot joins its training rows today;
  stock snapshots need the stocks added on the EDMP side ([ADR 0017](decisions/0017-edmp-connection.md)).
- The management, Q&A-pressure and Fed scales are uncalibrated assumptions, and the
  agents read each 6,000-character section on its own, so an answer split across two Q&A
  sections is judged in pieces.
- Finnhub tags every ticker a story mentions, so roundups and peer stories reach a stock;
  the relevance agent has to sort them out.
- About 44% of news articles couldn't be extracted and are headline + summary only.
- The collector maps tickers to CIKs from a fixed config, which is fine for 10 large caps but
  not point-in-time for a changing universe.
