# How the workflow works

The measurement workflow turns a pile of documents about a stock into one **snapshot** per
stock and cutoff time. It runs in five stages. LLM agents only **label**; plain code does
everything else: filtering, routing, checking, arithmetic. The whole thing is one LangGraph
graph ([`graph.py`](../src/market_sentiment/graph.py)); why it's built this way is in
[design.md](design.md).

## The five stages

```mermaid
flowchart LR
    docs[/"documents<br/>(news, filings, calls,<br/>Reddit, Fed)"/] --> s1
    s1["1. Filter<br/>keep what was available<br/>before the cutoff"]:::code
    s2["2. Label each document<br/>a few specialist agents,<br/>one question each"]:::llm
    s3["3. Group into stories<br/>grouping agent decides,<br/>code enforces the rules"]:::both
    s4["4. Compute features<br/>tone, gaps, change,<br/>coverage"]:::code
    s5["5. Read the snapshot<br/>reading agent: overall<br/>direction, key stories"]:::llm
    out[/"snapshot per stock<br/>+ one for the Fed"/]
    s1 --> s2 --> s3 --> s4 --> s5 --> out
    classDef llm fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef code fill:#f1f5f9,stroke:#475569,color:#0f172a
    classDef both fill:#ede9fe,stroke:#6d28d9,color:#0f172a
```

Blue: LLM agents. Grey: plain code. Purple: an agent answers and code checks and combines.

| Stage | Who | What happens | Output file |
| --- | --- | --- | --- |
| 1. Filter | code | Keep documents available in the window before the cutoff (`max(published_at, observed_at)`), for the requested stocks; send each to the subgraph for its source | (none) |
| 2. Label | **LLM** | Each document goes to the specialists for its source (table below), in parallel. Each answers one question with closed labels and a quote; code checks the quote is really in the text, asks every question 3 times and keeps the majority. Code then turns the labels into a tone, a credibility and flags. | `measurements.jsonl` |
| 3. Group | **LLM** + code | Code links the obvious (same event ID, identical text). The grouping agent sorts the rest into stories, asked twice with the documents in opposite orders; documents stay together only where both answers agree. A relation agent says how each later document relates to the story's first one (confirms, adds new, contradicts...). | `groupings.jsonl`, `stories.jsonl`, `relations.jsonl` |
| 4. Compute | code | Per stock: tone with each story counted once, tone by source, fact vs perception, change since the last cutoff, coverage and a sufficiency flag. Fed documents build a separate Fed snapshot. | `snapshots.jsonl`, `macro_snapshots.jsonl` |
| 5. Read | **LLM** | The reading agent sees the snapshot's numbers and story labels (no text) and gives an overall direction and the key stories, asked in both orders; if the orders disagree, there is no reading. | in `snapshots.jsonl` |

Anything an agent can't answer validly after 3 attempts goes to `quarantine.jsonl` and the
run continues. `trace.jsonl` records every step and LLM call (time, tokens, cost, cache hit).

## What each agent is asked

Each source gets the questions that make sense for it. The Fed has its own three.

| Specialist | The question | News | News (summary only) | Filing | Reddit | Call: prepared remarks | Call: Q&A |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `event` | What happened, good or bad for the stock, how big, reported or forward-looking? | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `fact` | Confirmed fact, attributed report, opinion or rumor? How hedged? | ✓ | | ✓ | ✓ | ✓ | ✓ |
| `crowd` | What emotion, how intense, sarcastic? | ✓ | | | ✓ | | |
| `relevance` | Is the stock the subject or a mention? The author's own stance? | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `integrity` | Promotion, manipulation or an injected instruction? | ✓ | | | ✓ | | |
| `management` | Management's tone; guidance raised, kept, lowered or none? | | | | | ✓ | |
| `qa_pressure` | How skeptical are the analysts, about what? | | | | | | ✓ |

Fed documents (statements, press conferences, minutes): `policy_stance` (hawkish, dovish,
neutral, mixed), `policy_focus` (inflation, jobs, growth...) and `policy_guidance` (the rate
path and how certain). Summary-only news feeds events and relevance, never tone
([ADR 0020](decisions/0020-feature-definitions-summary-rule-timing.md)).

How good each answer is, against a stronger model and the owner's verdicts:
[label-check.md](label-check.md).

## Follow one story through every step

`scripts/explain_story.py` prints one story's whole trail from a run's output files, with
every line tagged `[LLM]` or `[code]`. It makes no LLM calls.

```bash
python scripts/explain_story.py data/runs/<run>/<cutoff> --symbol AAPL        # every AAPL story
python scripts/explain_story.py data/runs/<run>/<cutoff> --story story:AAPL:...  # one story
```

On the synthetic example (`--stub`, so the labels come from a keyword heuristic, not a
model), Apple's Q4 results story at the first cutoff:

```text
STORY story:AAPL:d65bfd42e3: AAPL, 4 document(s), event guidance, first seen 2026-11-09T20:36:00Z

1. Grouping: which documents are one story
   [LLM] the grouping agent saw 6 documents about AAPL and was asked twice, in both orders: same answer (stable)
   [code] linked before asking (shared event ID or identical text): [{'document_a': 'synthetic:aapl-8k-q4', 'document_b': 'synthetic:wire-aapl-1', 'method': 'shared_event_id'}, {'document_a': 'synthetic:portal-aapl-1', 'document_b': 'synthetic:wire-aapl-1', 'method': 'identical_text'}]
   [code] final: documents stay together only where both orders agreed

2. Each document: the specialists' labels (LLM) and the tone code computes
   1. synthetic:aapl-8k-q4  (synthetic-sec-8k, filing, full, available 2026-11-09T20:36:00Z)
      [code] routed to the `filing` subgraph; credibility official
      [LLM] event        event_type=guidance, direction=neutral, magnitude=medium, orientation=forward_looking
            quote: "Apple Inc."
      [LLM] fact         claim_status=confirmed_fact, hedging=none
      [LLM] relevance    relevance=primary, stance=neutral
      [code] tone +0.00 from direction x magnitude
      (the story's first document: the anchor)
   2. synthetic:portal-aapl-1  (synthetic-portal, news, full, available 2026-11-09T20:56:00Z)
      [code] routed to the `news` subgraph; credibility other_news
      [LLM] event        event_type=guidance, direction=mixed, magnitude=medium, orientation=forward_looking
            quote: "Apple beat analyst revenue estimates for the fourth quarter as iPhone sales rose, but its December-quarter growth outlook of 3% to 5% came in below the 7% Wall "
      [LLM] fact         claim_status=attributed_report, hedging=none
      [LLM] crowd        emotion=neutral, intensity=medium, sarcasm=False
      [LLM] relevance    relevance=primary, stance=neutral
      [LLM] integrity    manipulation=none
      [code] tone +0.00 from direction x magnitude
      [code] relation to synthetic:wire-aapl-1: repeats (identical text)
   3. synthetic:reddit-aapl-1  (synthetic-reddit, social, full, available 2026-11-09T21:06:00Z)
      [code] routed to the `social` subgraph; credibility social
      [LLM] event        event_type=guidance, direction=negative, magnitude=large, orientation=forward_looking
            quote: "AAPL guidance is a joke."
      [LLM] fact         claim_status=opinion, hedging=none
      [LLM] crowd        emotion=fear, intensity=medium, sarcasm=False
      [LLM] relevance    relevance=primary, stance=bearish
      [LLM] integrity    manipulation=none
      [code] tone -1.00 from direction x magnitude
      [LLM] relation to synthetic:aapl-8k-q4: confirms, asked in both orders (stable)
   4. synthetic:wire-aapl-1  (synthetic-wire, news, full, available 2026-11-09T20:42:00Z)
      [code] routed to the `news` subgraph; credibility established_news
      [LLM] event        event_type=guidance, direction=mixed, magnitude=medium, orientation=forward_looking
            quote: "Apple beat analyst revenue estimates for the fourth quarter as iPhone sales rose, but its December-quarter growth outlook of 3% to 5% came in below the 7% Wall "
      [LLM] fact         claim_status=attributed_report, hedging=none
      [LLM] crowd        emotion=neutral, intensity=medium, sarcasm=False
      [LLM] relevance    relevance=primary, stance=neutral
      [LLM] integrity    manipulation=none
      [code] tone +0.00 from direction x magnitude
      [LLM] relation to synthetic:aapl-8k-q4: confirms, asked in both orders (stable)

3. [code] Story tone -0.25: the mean tone of its counted documents

4. Into the AAPL snapshot at 2026-11-09T23:00:00Z
   [code] stock tone -0.42 = mean over its 3 stories, each story counted once (per document it would be -0.33)
   [LLM] reading: bearish (medium confidence); this story is a key driver; asked in both orders (stable)
```

Read it top to bottom to see where a number came from. The stock's tone (−0.42) is the mean
over its stories: this one counts once at −0.25, though it has four documents. The Reddit
post's "large negative" moves it; the official 8-K and the wire story are neutral. To
question a label, look at its quote and its sample agreement. To question a number, look at
the `[code]` line above it.

For the real corpus, the same command works on any `data/runs/poc-v3/<cutoff>` folder; the
quotes are licensed text, so keep that output out of the repository. A fully worked real
example, from collection to an EDMP row: [pipeline-walkthrough.md](pipeline-walkthrough.md).

## Why a fixed graph

- **Checkable.** Each agent sees one text and answers one question, with a quote code can
  check. No agent passes reasons to another, so a wrong label can be traced to one call.
- **Repeatable.** Inputs and parallel results are sorted, and every answer is cached, so the
  same inputs give the same outputs.
- **Honest about failure.** Invalid answers are quarantined, never replaced by a neutral
  default; running out of budget stops the run.
- **Stable under order.** Grouping, relations and the reading are asked in both orders, and
  each records whether the answers agreed ([design.md, section 8](design.md#8-models-samples-cost-and-storage)).

The tool-using agents that investigate stories afterwards (analyst, verifier, critic) are a
separate layer on top of this one: [ADR 0022](decisions/0022-event-intelligence-agent-layer.md).

## Appendix: the graph exactly as LangGraph compiles it

For developers. One compiled **subgraph per source**: `news`, `news_summary`, `filing`,
`social`, `transcript_prepared`, `transcript_qa` and `fed`, chosen by `rules.route`. Fan-out
uses LangGraph's `Send`: one subgraph run per (document, symbol) pair, one `group_stories`
run per stock (or per block above 25 documents), one `relate` run per related pair, one
`read` run per stock. Parallel branches merge through list reducers and are sorted. The
`fed` subgraph measures Fed text as symbol `FED`, skips stories and relations, and feeds only
the Fed snapshot ([ADR 0018](decisions/0018-fed-and-transcript-subgraphs.md)). Regenerate the
raw diagram with:

```bash
python -c "from market_sentiment import build_graph; from market_sentiment.llm import StubAgentModel; print(build_graph(StubAgentModel()).get_graph(xray=1).draw_mermaid())"
```

```mermaid
graph TD;
    start([START]) --> prepare
    prepare -.-> news_start
    prepare -.-> filing_start
    prepare -.-> social_start
    prepare -.-> ns_start
    prepare -.-> tp_start
    prepare -.-> tq_start
    prepare -.-> fed_start
    prepare -.-> plan_grouping
    subgraph news
        news_start([start]) --> news_event[event] & news_fact[fact] & news_crowd[crowd] & news_relevance[relevance] & news_integrity[integrity]
        news_event & news_fact & news_crowd & news_relevance & news_integrity --> news_validate[validate]
    end
    subgraph filing
        filing_start([start]) --> filing_event[event] & filing_fact[fact] & filing_relevance[relevance]
        filing_event & filing_fact & filing_relevance --> filing_validate[validate]
    end
    subgraph social
        social_start([start]) --> social_event[event] & social_fact[fact] & social_crowd[crowd] & social_relevance[relevance] & social_integrity[integrity]
        social_event & social_fact & social_crowd & social_relevance & social_integrity --> social_validate[validate]
    end
    subgraph news_summary
        ns_start([start]) --> ns_event[event] & ns_relevance[relevance]
        ns_event & ns_relevance --> ns_validate[validate]
    end
    subgraph transcript_prepared
        tp_start([start]) --> tp_event[event] & tp_fact[fact] & tp_relevance[relevance] & tp_management[management]
        tp_event & tp_fact & tp_relevance & tp_management --> tp_validate[validate]
    end
    subgraph transcript_qa
        tq_start([start]) --> tq_event[event] & tq_fact[fact] & tq_relevance[relevance] & tq_qa[qa_pressure]
        tq_event & tq_fact & tq_relevance & tq_qa --> tq_validate[validate]
    end
    subgraph fed
        fed_start([start]) --> fed_stance[policy_stance] & fed_focus[policy_focus] & fed_guidance[policy_guidance]
        fed_stance & fed_focus & fed_guidance --> fed_validate[validate]
    end
    news_validate --> plan_grouping
    filing_validate --> plan_grouping
    social_validate --> plan_grouping
    ns_validate --> plan_grouping
    tp_validate --> plan_grouping
    tq_validate --> plan_grouping
    fed_validate --> plan_grouping
    plan_grouping -.-> group_stories
    plan_grouping -.-> build_stories
    group_stories --> build_stories
    build_stories -.-> relate
    build_stories -.-> build_snapshots
    relate --> build_snapshots
    build_snapshots -.-> read
    build_snapshots -.-> finalize
    read --> finalize
    finalize --> finish([END])
```

| Node | Kind | Reads | Writes | Quarantined when |
| --- | --- | --- | --- | --- |
| `prepare` | code | `documents`, `events`, `as_of`, `window_hours`, `symbols` | `eligible`, `known_events`, normalised `symbols` | `as_of` has no timezone, the window isn't positive, there are no symbols, a document is invalid, or one ID has conflicting content |
| `news`, `news_summary`, `filing`, `social`, `transcript_prepared`, `transcript_qa` | subgraph | one `document` and one `symbol` | `measurements` (one record) | a specialist gives no valid answer after 3 attempts, or a quote fails the check |
| `fed` | subgraph (macro branch) | one Fed `document`, symbol `FED` | `macro_measurements` (one record) | as above |
| `event`, `fact`, `crowd`, `relevance`, `integrity`, `management`, `qa_pressure`, `policy_stance`, `policy_focus`, `policy_guidance` | LLM, inside the subgraphs | the document and symbol | that feature's labels and a quote | (retries inside the model layer) |
| `validate` | code, inside the subgraphs | all specialist outputs | a `Measurement` with `tone`, `credibility`, `flags`, `section`; in `fed`, a `MacroMeasurement` with `kind` and `stance_score` | a missing output or a failed quote check |
| `plan_grouping` | code | `measurements`, document texts | one block per stock with its known same-story pairs (shared event ID, identical text); single documents recorded directly | |
| `group_stories` | LLM, both orders | one block's documents and known pairs, collapsed into units (hard-linked documents are one unit) | one `GroupingDecision`: both answers and the final grouping (where they disagree, documents stay together only if both agreed) | no valid grouping after 3 attempts (every document exactly once, known pairs together) |
| `build_stories` | code | `measurements`, all `groupings` | `stories` from the final groupings, plus `repeats` relations for identical copies | |
| `relate` | LLM, both orders | one story, its anchor and one later document | one `Relation`, `uncertain` if the two orders disagree | no valid answer after 3 attempts |
| `build_snapshots` | code | measurements, stories, known events, `history`; macro measurements, `macro_history` | one `AgentSnapshot` per symbol, without a reading; one `MacroSnapshot` for `FED` when Fed documents are in the window | |
| `read` | LLM, both orders | one snapshot's numbers and story labels (no text) | a reading, or none if the orders disagree | no valid answer after 3 attempts |
| `finalize` | code | snapshots and readings | `results`, sorted by symbol; `macro_snapshots` with their quarantine count | |

If a step has nothing to fan out to (no eligible documents, no stock with more than one
document, no multi-document stories, no stock with stories), the graph skips straight to the next code
node.
