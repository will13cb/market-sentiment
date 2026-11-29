# Docs

Scope for now: **individual US-listed stocks** (for example AAPL, MSFT, NVDA).
News about one company is easier to assign to a symbol, and easier to check, than
macro or ETF stories. A story about "Apple's quarterly results" clearly concerns AAPL,
whereas whether an FOMC statement is good or bad for SPY or TLT is a research
assumption. The Fed is measured as its own branch, and EDMP's ETFs get the Fed features plus
a simple equal-weighted rollup of the stock features ([edmp-inputs.md](edmp-inputs.md));
the proper treatment of ETFs and macro is in [later-etfs-and-macro.md](later-etfs-and-macro.md).

| Page | What it covers |
| --- | --- |
| [pipeline-walkthrough.md](pipeline-walkthrough.md) | **One real example, step by step:** Apple's Q4 results and the Oct 28 FOMC meeting traced from collection through every agent and rule to an EDMP training row, with the real records |
| [context-sensitivity.md](context-sensitivity.md) | **Experiment:** how much text the agents need. The same 165 articles from headline, summary, first 1,500 characters and full text; labels drain toward neutral as text shrinks, and confidence doesn't warn |
| [poc-report.md](poc-report.md) | **Proof-of-concept results:** the full real-corpus run (10 stocks, 49 cutoffs, $4.87): agreement, order checks, quarantines, news noise, earnings-call and Fed findings, EDMP, limits |
| [design.md](design.md) | **Start here.** The living design document: principles, architecture, what the agents measure, deterministic rules, coverage, snapshot fields, cost, testing, limitations |
| [roadmap.md](roadmap.md) | **What's next:** the proof-of-concept steps (Fed and transcript subgraphs, first real-text run, EDMP, write-up), then the longer phases (label reliability, volume, EDMP, weighing) |
| [cli.md](cli.md) | **Command reference:** every command and option, the input contract, outputs, collection, the event agents, the EDMP load, point-in-time rules, validation |
| [decisions/](decisions/README.md) | Architecture Decision Records: why each design choice was made |
| [orchestration.md](orchestration.md) | **How the workflow works:** the five stages (which are agents, which are code), what each agent is asked per source, and how to follow one story through every step with `scripts/explain_story.py`; the compiled graph in an appendix |
| [project-parts.md](project-parts.md) | The project's parts with a drawing: what is built (measurement, event agents, EDMP connection, label check) and planned, and how the confabulation research relates |
| [inputs.md](inputs.md) | The kinds of input that carry stock sentiment, what each one means, how it maps onto the document fields, and the timing traps |
| [data-provenance.md](data-provenance.md) | **Where this project's data comes from:** the five sources, how each is fetched, where it is stored (public archive branch or private S3), and live vs replay timestamps |
| [data-sources.md](data-sources.md) | The landscape of possible sources (free and paid, timestamp quality, history, licensing); what is actually used is in data-provenance.md |
| [weighing.md](weighing.md) | Plan (not built): who weighs news importance, the nested tuning loop with a quant model, lockbox and trial log, and what to measure (IC, costs, stability) |
| [label-check.md](label-check.md) | **Label check:** the workflow's labels against Claude Opus 4.5 on a 60-pair sample; agreement per field, the positive lean, what the owner adjudicates |
| [edmp-inputs.md](edmp-inputs.md) | **What goes into EDMP:** Fed, ETF rollup, stock and event features; the ETF map and its simplifications; how to load |
| [later-etfs-and-macro.md](later-etfs-and-macro.md) | Plan (not built): ETF sentiment from constituents and clusters, macro sentiment, and the point-in-time traps |

The main [README](../README.md) covers installation, the CLI, inputs and outputs.
