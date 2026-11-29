"""Stock sentiment rolled up to EDMP's ETFs (`config/etf_map.json`).

Each ETF gets the equal-weighted mean of its mapped stocks' snapshots at a cutoff, over the
stocks that had scored documents ("covered"), plus how many were covered. No holdings data:
the mapping is fixed and equal-weighted, a stated simplification. Uncovered means "no
news", so tone is null, never 0. Only snapshots of one version (model, rules, prompt,
window) are combined.
"""

import json
from collections import defaultdict
from pathlib import Path

from .schemas import AgentSnapshot

MAP_PATH = Path(__file__).resolve().parents[2] / "config" / "etf_map.json"
FIELDS = ("tone_mean", "fact_perception_gap", "management_tone_mean", "qa_pressure_mean")


def load_map(path: Path = MAP_PATH) -> dict:
    return json.loads(path.read_text())


def _mean(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 6) if values else None


def rollup(stocks: list[tuple[AgentSnapshot, str]], etf_map: dict) -> list[dict]:
    """One row per (ETF, cutoff, version) where at least one mapped stock has a snapshot."""
    groups = defaultdict(dict)
    for snap, version in stocks:
        key = (snap.as_of, snap.window_hours, snap.model, snap.coverage.rules_version, version)
        groups[key][snap.symbol] = snap
    rows = []
    for (as_of, window, model, rules_version, version), by_symbol in sorted(groups.items()):
        for etf, members in sorted(etf_map["etfs"].items()):
            present = [by_symbol[s] for s in members if s in by_symbol]
            if not present:
                continue
            covered = [s for s in present if s.document_count > 0 and s.tone_mean is not None]
            rows.append({
                "symbol": etf, "as_of": as_of.isoformat(), "window_hours": window,
                "model": model, "rules_version": rules_version, "prompt_version": version,
                "map_version": etf_map["version"], "constituents": len(members),
                "covered": len(covered), "coverage_share": round(len(covered) / len(members), 6),
                "document_count": sum(s.document_count for s in present),
                **{f: _mean(getattr(s, f) for s in covered) for f in FIELDS},
                "replay_share": max((s.replay_share or 0) for s in present),
                "covered_symbols": sorted(s.symbol for s in covered)})
    return rows
