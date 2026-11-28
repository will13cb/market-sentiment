# Docs

Scope for now: **individual US-listed stocks** (for example AAPL, MSFT, NVDA).
News about one company is easier to assign to a symbol, and easier to check, than
macro or ETF stories. A story about "Apple's quarterly results" clearly concerns AAPL,
whereas whether an FOMC statement is good or bad for SPY or TLT is a research
assumption. ETFs, rates and macro come later; see
[later-etfs-and-macro.md](later-etfs-and-macro.md).

| Page | What it covers |
| --- | --- |
| [project-parts.md](project-parts.md) | Start here: the project's parts, what is built or planned, and how the confabulation research relates |
| [orchestration.md](orchestration.md) | Diagrams of the LangGraph pipeline: nodes, shared state, injected scorers, outputs |
| [inputs.md](inputs.md) | The kinds of input that carry stock sentiment, what each one means, how it maps onto this pipeline's document fields, and the timing traps |
| [data-sources.md](data-sources.md) | Where to get each input: free and paid sources, timestamp quality, history depth, licensing |
| [weighing.md](weighing.md) | Plan (not built): who weighs news importance, the nested tuning loop with a quant model, lockbox and trial log, and what to measure (IC, costs, stability) |
| [later-etfs-and-macro.md](later-etfs-and-macro.md) | Plan (not built): ETF sentiment from constituents and clusters, macro sentiment, and the point-in-time traps |

The main [README](../README.md) covers installation, the CLI and the EDMP connection.
