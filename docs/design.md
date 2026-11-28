# Design

**Living document.** It describes the system as it is now. Why each choice was made is
recorded in the [decision records](decisions/README.md); add a new record when a
decision changes, and update this page to match.

Last updated: 2026-11-28 · prompts `agents-v2` · rules `rules-2` · snapshot schema `agents-1`

## 1. Purpose and scope

Measure **market sentiment for individual US stocks** from timestamped text (news,
company filings, Reddit-style posts). The output is a per-stock **snapshot of many
features** at a cutoff time, for later use as model inputs in EDMP. The output is not a
single tone score.

In scope: measuring what texts say, linking them into stories, comparing facts with
perception, tracking change over time and estimating how much of the picture the
analysed texts cover.

Out of scope for now: fetching data (texts are supplied), ETFs and macro
([later-etfs-and-macro.md](later-etfs-and-macro.md)), deciding how much each feature
predicts returns ([weighing.md](weighing.md)), and loading into EDMP
([ADR 0006](decisions/0006-defer-edmp-integration.md)).

## 2. Principles

1. **LLMs read, code combines.** A model reads text and picks labels from closed lists,
   plus a quote, or answers a yes/no reading question such as "same story?". Every count,
   average, subtraction, threshold, cluster and flag across documents is deterministic
   code in `rules.py` and `analytics.py`
   ([ADR 0002](decisions/0002-llms-label-code-decides.md),
   [ADR 0011](decisions/0011-llm-judged-story-linking.md)).
2. **No stored reasons.** Outputs reject extra fields, so no model-written rationale is
   kept or passed to a later step. Quotes are checked against the text. This is a
   precaution: whether stored reasons steer later choices is an open research question
   ([inputs.md, rule 2](inputs.md#5-rules-that-keep-the-features-honest)).
3. **Point in time.** A document counts only once it is available
   (`max(published_at, observed_at)`) inside `(as_of - window, as_of]`. Change over
   time reads only earlier snapshots.
4. **Order must not matter.** Questions whose answer could depend on presentation
   order are asked in both orders. If the answers disagree, the result is withheld
   ([ADR 0007](decisions/0007-ask-order-sensitive-questions-both-ways.md)).
5. **Missing is not neutral.** No coverage gives empty statistics and an explicit
   sufficiency flag, never a made-up zero.
6. **Reproducible and capped.** Every LLM answer is cached, so a rerun gives the same
   answers. Spend is capped across all runs against one store
   ([ADR 0004](decisions/0004-sqlite-store.md)).

## 3. Architecture

```mermaid
flowchart TB
    input[/"documents.jsonl + events.jsonl"/] --> prepare["prepare (code)<br/>validate, deduplicate, cutoff window"]
    prepare -- "news docs" --> news
    prepare -- "filing docs" --> filing
    prepare -- "social docs" --> social
    subgraph news["news subgraph"]
        n1["event"] & n2["fact"] & n3["crowd"] & n4["relevance"] --> nv["validate (code)"]
    end
    subgraph filing["filing subgraph"]
        f1["event"] & f2["fact"] & f4["relevance"] --> fv["validate (code)"]
    end
    subgraph social["social subgraph"]
        s1["event"] & s2["fact"] & s3["crowd"] & s4["relevance"] --> sv["validate (code)"]
    end
    news & filing & social --> propose["propose_links (code)<br/>event IDs, identical text,<br/>candidate pairs"]
    propose --> judge["judge_link (LLM, both orders)<br/>same story?"]
    judge --> build["build_stories (code)<br/>cluster confirmed links"]
    build --> relate["relate (LLM, both orders)"]
    relate --> snap["build_snapshots (code)<br/>features, fact vs perception,<br/>change over time, coverage"]
    store[("SQLite store<br/>cache, spend, history")] -.-> snap
    snap --> read["read (LLM, both orders)"]
    read --> fin["finalize (code)"]
    fin --> out[/"measurements, stories,<br/>relations, snapshots"/]
```

Node by node, with the graph exactly as LangGraph compiles it:
[orchestration.md](orchestration.md).

| Module | Responsibility |
| --- | --- |
| `models.py` | Input contract: `Document`, `KnownEvent` |
| `schemas.py` | LLM output schemas (closed labels and quotes) and the records the graph produces |
| `prompts.py` | One prompt per source type and feature, plus relation and reading prompts. `PROMPT_VERSION` |
| `llm.py` | `AgentModel` interface: Bedrock Converse model (cache, retries, quote check, budget) and an offline stub |
| `rules.py` | Every deterministic rule, versioned by `RULES_VERSION` |
| `analytics.py` | Link proposals and story clustering, snapshot features, coverage, the reading payload |
| `graph.py` | The LangGraph graph and the source subgraphs |
| `store.py` | SQLite: LLM cache, spend ledger, snapshot history |
| `cli.py` | Runs one or more cutoffs (oldest first) and writes output files |

## 4. What the agents measure

Each eligible (document, symbol) pair is routed to the subgraph for its `source_type`.
There, each feature specialist runs in parallel with a prompt written for that kind of
text. The `validate` node then checks every quote, attaches deterministic fields and
emits one **measurement**.

| Feature specialist | Labels | Runs on |
| --- | --- | --- |
| `event` | `event_type` (earnings, guidance, m_and_a, legal_regulatory, analyst, product, macro, other), `direction` (positive, negative, mixed, neutral), `magnitude` (small, medium, large: the size stated in the text), `orientation` (reported, forward_looking, none) | news, filing, social |
| `fact` | `claim_status` (confirmed_fact, attributed_report, rumor, opinion), `hedging` (none, some, heavy) | news, filing, social |
| `crowd` | `emotion` (fear, greed, hype, anger, optimism, neutral, mixed), `intensity` (low, medium, high), `sarcasm` (true/false) | news (tone of coverage), social |
| `relevance` | `relevance` (primary, secondary, mention), `stance` (bullish, bearish, neutral, mixed) | news, filing, social |

Every specialist also returns a `quote`. Deterministic fields added by `validate`:
`credibility` (official, established_news, other_news, social), `tone`, `flags`, the
text hash, availability time, `engagement` and the model and prompt versions.

## 5. Deterministic rules (`rules.py`, `rules-2`)

| Rule | Value | Used for |
| --- | --- | --- |
| `DIRECTION_SIGN`, `MAGNITUDE_WEIGHT` | sign × weight (small 1/3, medium 2/3, large 1) | `tone` of a measurement, in [-1, 1] |
| `EXCLUDED_RELEVANCE` | `mention` | Passing mentions are counted, not scored |
| `INJECTION_PATTERNS` | "ignore previous instructions", "rate X as" and similar | Flags `prompt_injection`; flagged documents are counted, not scored |
| `ESTABLISHED_NEWS_SOURCES` | wire services and major outlets | `credibility` tier |
| `INTENSITY_SCORE` | low 1/3, medium 2/3, high 1 | Crowd intensity mean |
| `FACTUAL_CLAIMS`, `FACTUAL_SOURCE_TYPES` | `confirmed_fact` from news or filings; filings always | Fact side of the fact-vs-perception gap. Social posts are never factual. |
| `DIVERGENCE_THRESHOLD` | 0.5 | Flags the gap as divergent |
| `LINK_CANDIDATE_HOURS`, `LINK_CANDIDATE_JACCARD` | 24 h; same event type or trigram Jaccard ≥ 0.2 | Which pairs the same-story agent is asked about |
| `LINK_MAX_CANDIDATES` | 30 per symbol, most similar first | Bounds the cost of link judging |
| `EXPECTED_SOURCES` | per event type, e.g. earnings: filing, news, social | Source breadth |
| `SUFFICIENCY` | ≥ 3 documents; known-event coverage, story coverage and breadth ≥ 0.5 | The sufficiency flag. **Uncalibrated assumptions**, chosen in advance, not fitted. |

Change any value, and bump `RULES_VERSION`. Snapshot history only compares snapshots
computed under the same rules, prompts, model and window.

## 6. Stories, relations and coverage

**Linking: code proposes, the LLM decides, code clusters**
([ADR 0011](decisions/0011-llm-judged-story-linking.md)). Within one symbol:

1. **Code links** documents that share an event ID or have identical text. No judgement
   is needed.
2. **Code proposes** other pairs within 24 hours that have the same event type or similar
   wording (trigram Jaccard ≥ 0.2), most similar first, at most 30 per symbol.
3. **The same-story agent** judges each candidate pair twice, with the texts swapped.
   The pair is linked only if both answers are yes. If they disagree, it is not linked and
   is recorded with `same_story: null`.
4. **Code clusters** the confirmed links into stories (union-find). The earliest
   document anchors each story.

Every decision is written to `links.jsonl` with its method (`shared_event_id`,
`identical_text`, `llm_both_orders`).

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

## 7. Snapshot output (`agents-1`)

One snapshot per requested symbol and cutoff, in `snapshots.jsonl`:

| Field | Meaning |
| --- | --- |
| `schema_version`, `symbol`, `as_of`, `window_hours`, `model` | Identity of the snapshot |
| `document_count`, `mention_only_count`, `flagged_count`, `story_count` | Scored documents, passing mentions, flagged documents, stories |
| `tone_mean`, `tone_std` | Mean and spread of measurement tone (scored documents) |
| `event_type_counts`, `event_type_tone` | Count and mean tone per event type: the buckets the weighing model learns from |
| `claim_status_shares`, `heavy_hedging_share` | How factual and how hedged the coverage is |
| `social_document_count`, `social_engagement` | Retail attention |
| `crowd_emotion_counts`, `crowd_intensity_mean`, `sarcasm_share`, `stance_agreement` | Crowd mood (social posts). Agreement is the share holding the majority stance. |
| `factual_tone`, `perceived_tone`, `fact_perception_gap`, `fact_perception_divergent` | Fact vs perception: factual = filings and confirmed facts from news; perceived = everything else |
| `previous_as_of`, `tone_change`, `document_count_change`, `attention_change`, `new_event_types` | Change against the latest earlier snapshot computed the same way. Empty when there is none. |
| `coverage` | The coverage measures above: `known_events_in_window`, `known_event_coverage`, `observed_stories`, `estimated_total_stories`, `estimated_total_low`, `estimated_total_high`, `story_coverage_estimate`, `source_breadth`, `sufficient`, `insufficient_reasons`, `rules_version` |
| `reading`, `reading_order_stable` | The reading agent's `direction`, `confidence` and `key_driver_story_ids`. It sees numbers and labels only, never text. It is withheld (empty) when two orderings disagree. |

The run also writes `measurements.jsonl`, `links.jsonl`, `stories.jsonl` and
`relations.jsonl`, so every
snapshot can be traced to its documents and quotes.

## 8. Models, cost and storage

- **Model:** `openai.gpt-oss-120b-1:0` on Bedrock (Converse API), about $0.15 / $0.60
  per million tokens ([ADR 0005](decisions/0005-gpt-oss-120b-default.md)). It can be
  switched per run with `--model`. Claude Haiku 4.5 is available on the account as a
  quality reference, at about 7x the price.
- **Calls per run:** 3–4 specialists per (document, symbol), 2 per candidate link pair,
  2 per related document pair, 2 per symbol reading. Invalid answers are retried up to 3 times, then the run stops.
- **Budget:** `--budget-usd` (default $10) caps total spend recorded in the store. Before
  each call, a worst-case estimate is reserved, so parallel calls can't overshoot.
- **Store:** `data/store.sqlite` holds the cache (keyed by model, prompt, attempt and
  prompt version), the spend ledger and snapshot history. It is git-ignored.

**Live runs** (2026-11-28, synthetic set, two days, 14 + 7 measurements). Total spend
across every run so far: 274 calls, **$0.075**. A full two-day run takes about 36 seconds
and costs about $0.03; an identical rerun costs $0.00 from the cache.

| Run | What changed | Findings |
| --- | --- | --- |
| 1 (`agents-v1`, `rules-1`) | first live run | Quote slips stopped the run ([ADR 0009](decisions/0009-near-verbatim-quote-check.md)). A prompt-injection post was partly obeyed ([ADR 0010](decisions/0010-flag-injection-social-not-factual.md)). 1 of 6 readings was withheld as order-unstable. |
| 2 (`agents-v2`, `rules-2`) | same-story agent for linking ([ADR 0011](decisions/0011-llm-judged-story-linking.md)) | Correctly joined the sarcastic AAPL post to the earnings story and the NVDA hype post to the chip launch, and kept unrelated posts apart. Missed "Azure +34%… loading up on MSFT", which was never proposed as a candidate. **3 of 6 readings were withheld.** **Labels varied between fresh runs**: on the same text and prompt, the MSFT Reddit post went from `mixed` to `positive` and the 8-K from `medium` to `large`, moving MSFT's fact-vs-perception gap from +0.22 to +1.33. |

What run 2 means: with one sample per question, the both-orders check can't tell an
order effect from ordinary sampling noise, and single-sample labels are noisier than one
run suggests. The cache makes any one run reproducible, but it doesn't make it right.
Next steps, in order: (1) measure label agreement against a hand-labelled set and between
repeated samples; (2) ask each order several times, or lower the sampling temperature if
the model supports it, and include that in the cache key; (3) only then compare models.

## 9. Testing

- An offline suite (`pytest`) uses the keyword stub model and a fake Bedrock client. It
  covers the contract, retries, cache, budget, quote checks, linking, capture–recapture,
  the gap, change over time, order-sensitivity handling, injection flags, routing and
  the CLI backfill.
- `scripts/check_docs.py` (CI and a Claude Code hook) fails when the docs no longer match
  the code: CLI flags, input fields, snapshot fields, rule names, graph nodes.
- Live runs are manual (they cost money) and use the synthetic set in `examples/`.

## 10. Known limitations and open questions

- The synthetic set is small and fictional. Real labelling quality needs a hand-labelled
  sample, with per-field agreement for GPT-OSS against Claude Haiku 4.5.
- Labels vary between fresh runs of the same prompt (live run 2), and the order check uses
  one sample per order, so it can't separate order effects from sampling noise.
- Story linking only judges pairs that code proposes. A same-story pair outside 24 hours,
  or with a different event type and different wording, is never asked about.
- The sufficiency thresholds and the candidate filters are uncalibrated assumptions.
- Capture–recapture independence is violated by design (social posts react to news).
- Injection detection is a pattern list: it catches the obvious cases, not adversarial ones.
- `magnitude` relies on the model following a size rubric. Check it against hand labels.
- EDMP loading, real data ingestion and the weighing harness are not built yet.
