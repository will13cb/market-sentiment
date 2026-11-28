# 0019. A workflow of stateless specialists, not autonomous agents

- **Status:** accepted
- **Date:** 2026-11-28

## Context

An external audit pointed out that the system's "agents" are single-call LLM classifiers in
a fixed LangGraph graph. No agent uses tools, plans, keeps memory, talks to another agent
or revises its own work. In Anthropic's terms ("Building effective agents") this is a
**workflow**: *parallelization* (specialists fan out per source and feature, and questions
are sampled and asked in two orders) plus *orchestrator-workers* (one graph dispatches
documents, story groups and stocks to workers). Calling it "multi-agent" without
qualification would overstate it to an expert reader.

## Decision

- Describe the system as a **multi-agent workflow**: stateless LLM specialists orchestrated
  by a fixed graph, not autonomous agents. README, design principle 0 and AGENTS.md say so.
- Keep it that way for the measuring path. An instrument has to be:
  - **checkable:** every label is from a closed list with a quote checked against the
    text;
  - **cacheable and reproducible:** the same question gets the same cached answer;
  - **comparable:** history only compares like with like;
  - **free of carried-over reasoning:** no agent sees another's rationale (ADR 0002).
- Autonomy would buy adaptive reading (an agent deciding to fetch the filing behind a
  rumour, or re-reading a section). It would cost reproducibility, point-in-time control
  (a tool call can fetch information from after the cutoff) and per-call verifiability.
  If it is added later, it belongs outside the measurement: for example a research agent
  that proposes documents to collect, whose output enters the archive like any other
  source.
- Whether the decomposition into specialists is worth its cost (3–5 calls × 3 samples per
  document) is tested, not assumed: the ablation harness compares it with one combined
  call and with dictionary and FinBERT baselines on hand labels.

## Consequences

- The framing matches what an expert reviewer will see in the code.
- The design's value rests on the reliability machinery and on the ablation result, not
  on the word "agent".
