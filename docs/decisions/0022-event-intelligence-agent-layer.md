# 0022. An event-intelligence agent layer on top of the measurement workflow

- **Status:** accepted (choices by the project owner); amends 0019
- **Date:** 2026-11-29

## Context

The measurement workflow is deliberately not agentic (ADR 0019): stateless specialists
in a fixed graph, which keeps it checkable, cacheable and comparable. The project also
needs to show agentic AI on the tasks institutions care about: finding and classifying
events against a taxonomy, checking claims against official sources, revising its own
work, and evolving the taxonomy under control. These map onto the MSCI/Mila challenges
on multi-agent verification, information integrity and event intelligence. ADR 0019
already said where autonomy belongs: outside the measurement, working on its output.

## Decision

- **Where it sits.** A separate layer (`market_sentiment.agents`,
  `market-sentiment-events`) runs on a scoring run's stories. The measurement workflow
  stays the instrument and is unchanged.
- **The agents:**
  - **analyst:** a tool-using agent that searches and reads the archive, classifies the
    event and writes a cited record;
  - **verifier:** a tool-using agent that checks each claimed number against SEC filings
    and call transcripts;
  - **critic:** a reviewer that accepts the record or sends it back with issues, at most
    twice: a real loop in the LangGraph graph;
  - **taxonomy steward:** proposes new classes from unclassified events.
- **Tool protocol.** Native tool calling (Bedrock Converse `toolConfig`) with three tools:
  `search`, `read` and `finish`, whose input schema is the output model. A first version
  asked for JSON actions as text; GPT-OSS answered with reasoning only, because it is
  trained for native tool calls.
  - A `finish` that fails validation or the code checks goes back to the agent as a tool
    error, so it can correct itself.
  - It is testable offline with a scripted fake and a stub.
  - It goes through the same model layer as the measurement workflow, so calls are
    cached, budgeted, traced and replayable.
  - No free-text reasoning is stored; only actions and tool results.
- **Retrieval is point in time.** The tools only return documents available at or
  before the cutoff that name the stock. The analyst searches the window (168 hours). The
  verifier and critic see official documents (filings, call transcripts) of **any age up
  to the cutoff**, listed newest first: a claim made today is usually checked against a
  filing from weeks earlier.
  - Found in review after the first live run: with the window applied to the verifier
    too, JPM had no official document in reach at either sampled cutoff, and most claims
    came back "not found" because the evidence was out of view, not missing.
- **Code checks are not the agents' call.** A record or verdict that fails any of these
  is rejected and retried:
  - every cited document must have been read;
  - every quote must be in its document;
  - every claimed number must be in its own quote;
  - "supported" and "contradicted" must cite an official document the verifier read, with
    the value in the quote for "supported".
- **Registry.** One entry per real-world event across cutoffs. A story that shares a
  document with a known event updates it as a new version, and class changes are
  recorded. Only stories with documents the registry hasn't seen are re-analysed.
- **Taxonomy evolution under human control.** The steward's proposals are written as
  pending. `market-sentiment-events approve` is the only way a class is added, and it
  bumps the taxonomy version.
- **Features for EDMP,** per stock and cutoff: events and new events, accepted events,
  class counts, and claims supported, contradicted or not found.

## Consequences

- **Trusting the agents** rests on the code checks and on measured evaluation: planted
  wrong numbers and unsupported sentences, and consistency across versions. It does not
  rest on the agents' own statements.
- **Cost:** a few calls per story, only for new stories.
- **A simplification:** entity resolution is by shared documents only. Two stories about
  the same event with no document in common stay two events.
