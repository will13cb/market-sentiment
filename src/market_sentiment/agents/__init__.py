"""Event-intelligence agents on top of the measurement workflow (ADR 0022).

The measurement workflow stays the reliable instrument (stateless specialists, ADR 0019).
These agents work on its output: they use tools (point-in-time retrieval over the archive,
reading documents), verify numerical claims against filings and call transcripts, critique
and revise their own records, keep an event registry across days, and propose taxonomy
changes that only take effect after human approval.
"""
