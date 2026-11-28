# 0018. Fed and transcript subgraphs; peer and roundup relevance

- **Status:** accepted (choices by the project owner); amends 0010's scoring scope
- **Date:** 2026-11-28

## Context

The proof-of-concept corpus has Federal Reserve text (FOMC statements, press conferences,
minutes) and earnings-call transcripts, which the three stock subgraphs (news, filing,
social) don't fit. Fed text is not about one stock. A call has two different parts:
scripted prepared remarks and unscripted analyst Q&A. The first real news run also showed
that Finnhub tags every ticker a story mentions, so market roundups and competitor stories
reach a stock.

## Decision

- **Transcripts:** two subgraphs, `transcript_prepared` (event, fact, relevance and a
  `management` specialist: tone and outlook) and `transcript_qa` (event, fact, relevance
  and a `qa_pressure` specialist: analyst skepticism and topic). Routing uses the
  document's `section`, or its ID suffix for already-archived sections. Prepared remarks
  can count as factual (confirmed facts only); Q&A counts as perception.
- **Fed:** a `fed` subgraph in the same graph (a macro branch), with `policy_stance`,
  `policy_focus` and `policy_guidance` specialists. Fed documents always go there as symbol
  `FED`, skip stories and relations, and produce a separate `MacroSnapshot` (`macro-1`)
  with its own history: stance balance, focus, guidance, and the gap between the press
  conference and the statement. **It is not mixed into stock snapshots**: how a Fed stance
  maps onto a stock is a research question, not a rule.
- **Relevance** gains `peer` (mainly about a competitor or the sector) and `roundup` (a
  market wrap). Like `mention`, both are counted and not scored. The share of a stock's
  news that is off target is reported (`off_target_news_share`), as a finding about vendor
  tagging rather than something filtered away at ingestion.
- New snapshot fields: management tone and guidance counts, Q&A pressure and topics, and
  `retail_news_gap` (social tone minus news tone). Versions: prompts `agents-v4`, rules
  `rules-5`, snapshot schema `agents-4`.

## Consequences

- One LangGraph run now orchestrates six subgraphs over five source types, with a macro
  branch beside the stock path. That is the demonstration the proof of concept is for.
- The new label scales (management tone, skepticism, Fed stance and certainty) are
  uncalibrated assumptions, like the sufficiency thresholds.
- Each transcript section is read on its own (at most `AGENT_TEXT_CHARS`), so an exchange
  split across sections is judged in pieces.
- Earlier snapshots (`agents-3`, `rules-4`) are not compared with new ones: history is
  like for like.
