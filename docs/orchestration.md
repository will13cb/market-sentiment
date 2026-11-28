# LangGraph orchestration

The pipeline is one LangGraph `StateGraph` built in
[`src/market_sentiment/graph.py`](../src/market_sentiment/graph.py), with one compiled
**subgraph per source type**. Fan-out uses LangGraph's `Send`: one subgraph run per
(document, symbol) pair, one `group_stories` run per stock (or per block above 25
documents), one `relate` run per related document pair, and one `read` run per stock. Parallel branches merge through list reducers and are sorted afterwards, so the
output order is deterministic. Why it is built this way: [design.md](design.md).

Seven subgraphs: `news`, `news_summary` (headline + summary only: `event` and
`relevance`), `filing`, `social`, `transcript_prepared`, `transcript_qa` and `fed`. A document goes to one of them by `rules.route`. The `fed` subgraph is the macro
branch: it measures Fed text as symbol `FED`, waits at `plan_grouping` like the others,
skips stories and relations, and feeds only the macro snapshot built in `build_snapshots`
([ADR 0018](decisions/0018-fed-and-transcript-subgraphs.md)).

## Compiled graph

This is what LangGraph compiles, cleaned up for reading (`__start__` and `__end__`
renamed). Dashed edges are conditional fan-outs. Regenerate the raw version with:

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

## Nodes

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

## Why a fixed graph with stateless agents

- **No memory between calls.** Each specialist sees one text and one symbol and returns
  labels and a quote. Extra fields are rejected, so no rationale is stored or passed on,
  and an earlier output has no channel to influence a later one.
- **Deterministic order.** Documents, symbols and parallel results are sorted, so the same
  inputs give the same outputs, and cached answers make reruns identical.
- **Failures are quarantined, never hidden.** After three invalid attempts a step is
  written to `quarantine.jsonl` and skipped (`--strict` stops instead). There is no silent
  neutral fallback, and running out of budget always stops the run.
- **Repeated samples.** Every LLM question is asked `--samples` times at temperature 0, and
  both-orders questions are classified as stable, order effect or noise
  ([design.md, section 8](design.md#8-models-samples-cost-and-storage)).

See [inputs.md, section 5](inputs.md#5-rules-that-keep-the-features-honest) for the
reasoning behind these rules.
