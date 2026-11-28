# Agent instructions for market-sentiment

A multi-agent LangGraph *workflow* (stateless LLM specialists in a fixed graph, not
autonomous agents: ADR 0019) that measures what news, filings, Fed text, earnings-call
transcripts and Reddit posts say about single US stocks. **Goal right now: a proof of
concept that shows a well-designed AI agent system on real data, not finding alpha.**
Start with `docs/design.md`, then `docs/data-provenance.md` and `docs/decisions/`.

## Commands

```bash
uv run --locked --extra dev --extra collect pytest -q          # offline; Postgres tests skip
EDMP_TEST_DATABASE_URL=postgresql://… uv run --locked --extra dev --extra collect --extra postgres pytest -q
uv run --locked --extra dev --extra collect ruff check .
uv run --locked --extra dev --extra collect python scripts/check_docs.py   # must say "docs: up to date"
```

`scripts/check_docs.py` runs in CI and fails when code and docs drift (CLI flags, model
fields, snapshot fields, rules constants, versions, env vars, ADR links, graph nodes).
Claude Code ran it automatically after every edit; you must run it yourself after editing
any `.py` file, and update README/docs in the same change.

## Rules of the project

- **LLMs label, code decides** (ADR 0002), but don't force deterministic code where an
  LLM judgement is better (the owner's explicit feedback; e.g. story grouping and the
  integrity check are LLM agents). Agents return closed labels plus checked quotes.
- Any change to prompts → bump `PROMPT_VERSION` (`prompts.py`); to rules → bump
  `RULES_VERSION` (`rules.py`); to snapshot fields → bump the snapshot schema version.
  Add an ADR in `docs/decisions/` for design decisions and list it in its README.
- **Licensed text (news, transcripts, Reddit) never goes into the repository.** It lives
  only in the private S3 bucket `amzn-s3-ns-bucket7`, and locally under git-ignored
  `data/`. SEC and Fed text (public domain) goes to the `archive` branch.
- Storage is append-only. Never delete or overwrite S3 objects; supersede a bad run with
  `market-sentiment-collect retire` (ADR 0016).
- Never ask for secrets in chat; the owner sets them in GitHub or environment settings.
- Don't present the owner's research hypothesis (LLM "confabulation"/leakage) as proven.
- Ask the owner before big design changes. Commit to the feature branch; push to `main`
  only when asked.
- Tests use synthetic fixtures only, no network, no real third-party text.
