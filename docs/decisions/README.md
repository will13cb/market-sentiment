# Decision records

Architecture Decision Records: one short file per decision, never rewritten. When a
decision changes, add a new record that supersedes the old one, and update
[design.md](../design.md).

| # | Decision | Status |
| --- | --- | --- |
| 0001 | [Measure with source-then-feature agent subgraphs](0001-source-then-feature-subgraphs.md) | accepted |
| 0002 | [LLMs label, code decides](0002-llms-label-code-decides.md) | accepted, amended by 0011 and 0012 |
| 0003 | [Remove the single-scorer pipeline](0003-remove-single-scorer-pipeline.md) | accepted |
| 0004 | [SQLite store for cache, spend ledger and history](0004-sqlite-store.md) | accepted |
| 0005 | [GPT-OSS-120B as the default model](0005-gpt-oss-120b-default.md) | accepted |
| 0006 | [Defer EDMP integration; write files only](0006-defer-edmp-integration.md) | superseded by 0017 for the proof of concept; production use still deferred |
| 0007 | [Ask order-sensitive questions in both orders](0007-ask-order-sensitive-questions-both-ways.md) | accepted, refined by 0013 |
| 0008 | [Coverage measures and a sufficiency flag](0008-coverage-and-sufficiency.md) | accepted |
| 0009 | [Accept near-verbatim quotes](0009-near-verbatim-quote-check.md) | accepted |
| 0010 | [Flag prompt injection; social posts are never factual](0010-flag-injection-social-not-factual.md) | accepted, amended by 0012 and 0018 |
| 0011 | [Story linking: code proposes, the LLM decides, code clusters](0011-llm-judged-story-linking.md) | superseded by 0012 |
| 0012 | [Grouping agent for stories; integrity specialist](0012-grouping-agent-and-integrity-specialist.md) | accepted |
| 0013 | [Repeated samples, temperature 0, and order effect vs noise](0013-repeated-samples-and-temperature.md) | accepted |
| 0014 | [Quarantine a failing step instead of stopping the run](0014-quarantine-policy.md) | accepted |
| 0015 | [EDGAR 8-K collector, append-only archive branch, GitHub Actions schedule](0015-edgar-collector-and-archive.md) | accepted |
| 0016 | [Replay data for past windows; public archive branch vs private S3](0016-replay-data-and-storage-split.md) | accepted |
| 0017 | [Connect to EDMP: snapshot tables, an opt-in view, a loader that never creates assets](0017-edmp-connection.md) | accepted |
| 0018 | [Fed and transcript subgraphs; peer and roundup relevance](0018-fed-and-transcript-subgraphs.md) | accepted; amends 0010's scoring scope |
| 0019 | [A workflow of stateless specialists, not autonomous agents](0019-workflow-not-autonomous-agents.md) | accepted, amended by 0022 |
| 0020 | [Narrative only from full text; story- and source-weighted tone; Q&A timing](0020-feature-definitions-summary-rule-timing.md) | accepted; amends 0018 and 0016 |
| 0021 | [Context experiment: a noise floor and an analysis plan fixed in advance](0021-context-experiment-noise-floor.md) | accepted |
| 0022 | [An event-intelligence agent layer on top of the measurement workflow](0022-event-intelligence-agent-layer.md) | accepted; amends 0019 |
| 0023 | [Claude Opus 4.5 as the label-quality reference](0023-opus-as-label-reference.md) | accepted; amends 0005 |

Template for a new record: copy any file, set the next number, and fill in **Status**
(proposed, accepted, superseded by NNNN), **Date**, **Context**, **Decision** and
**Consequences**.
