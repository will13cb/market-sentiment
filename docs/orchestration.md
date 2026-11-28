# LangGraph orchestration

The pipeline is one LangGraph `StateGraph` built in
[`src/market_sentiment/graph.py`](../src/market_sentiment/graph.py), with one compiled
**subgraph per source type**. Fan-out uses LangGraph's `Send`: one subgraph run per
(document, symbol) pair, one `judge_link` run per candidate pair, one `relate` run per
related document pair, and one `read` run per symbol. Parallel branches merge through list reducers and are sorted afterwards, so the
output order is deterministic. Why it is built this way: [design.md](design.md).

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
    prepare -.-> propose_links
    subgraph news
        news_start([start]) --> news_event[event] & news_fact[fact] & news_crowd[crowd] & news_relevance[relevance]
        news_event & news_fact & news_crowd & news_relevance --> news_validate[validate]
    end
    subgraph filing
        filing_start([start]) --> filing_event[event] & filing_fact[fact] & filing_relevance[relevance]
        filing_event & filing_fact & filing_relevance --> filing_validate[validate]
    end
    subgraph social
        social_start([start]) --> social_event[event] & social_fact[fact] & social_crowd[crowd] & social_relevance[relevance]
        social_event & social_fact & social_crowd & social_relevance --> social_validate[validate]
    end
    news_validate --> propose_links
    filing_validate --> propose_links
    social_validate --> propose_links
    propose_links -.-> judge_link
    propose_links -.-> build_stories
    judge_link --> build_stories
    build_stories -.-> relate
    build_stories -.-> build_snapshots
    relate --> build_snapshots
    build_snapshots -.-> read
    build_snapshots -.-> finalize
    read --> finalize
    finalize --> finish([END])
```

## Nodes

| Node | Kind | Reads | Writes | Stops the run when |
| --- | --- | --- | --- | --- |
| `prepare` | code | `documents`, `events`, `as_of`, `window_hours`, `symbols` | `eligible`, `known_events`, normalised `symbols` | `as_of` has no timezone, the window isn't positive, there are no symbols, a document is invalid, or one ID has conflicting content |
| `news`, `filing`, `social` | subgraph | one `document` and one `symbol` | `measurements` (one record) | a specialist gives no valid answer after 3 attempts, or a quote fails the check |
| `event`, `fact`, `crowd`, `relevance` | LLM, inside the subgraphs | the document and symbol | that feature's labels and a quote | (retries inside the model layer) |
| `validate` | code, inside the subgraphs | all specialist outputs | a `Measurement` with `tone`, `credibility`, `flags` | a missing output or a failed quote check |
| `propose_links` | code | `measurements`, document texts | `links` that need no judgement (shared event ID, identical text) and `candidates` for the agent | |
| `judge_link` | LLM, both orders | one candidate pair | one `LinkDecision`: linked only if both orders say same story; `same_story: null` if they disagree | no valid answer after 3 attempts |
| `build_stories` | code | `measurements`, all `links` | `stories` (clusters of confirmed links), plus `repeats` relations for identical copies | |
| `relate` | LLM, both orders | one story, its anchor and one later document | one `Relation`, `uncertain` if the two orders disagree | no valid answer after 3 attempts |
| `build_snapshots` | code | measurements, stories, known events, `history` | one `AgentSnapshot` per symbol, without a reading | |
| `read` | LLM, both orders | one snapshot's numbers and story labels (no text) | a reading, or none if the orders disagree | no valid answer after 3 attempts |
| `finalize` | code | snapshots and readings | `results`, sorted by symbol | |

If a step has nothing to fan out to (no eligible documents, no candidate pairs, no
multi-document stories, no symbol with stories), the graph skips straight to the next code
node.

## Why a fixed graph with stateless agents

- **No memory between calls.** Each specialist sees one text and one symbol and returns
  labels and a quote. Extra fields are rejected, so no rationale is stored or passed on,
  and an earlier output has no channel to influence a later one.
- **Deterministic order.** Documents, symbols and parallel results are sorted, so the same
  inputs give the same outputs, and cached answers make reruns identical.
- **Errors stop the run.** After three invalid attempts a step fails the run. There is no
  silent neutral fallback.

See [inputs.md, section 5](inputs.md#5-rules-that-keep-the-features-honest) for the
reasoning behind these rules.
