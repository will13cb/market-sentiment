"""`market-sentiment-load-edmp`: load run outputs into an EDMP PostgreSQL warehouse.

- Macro (Fed) snapshots always load: they are keyed by time and join to every EDMP asset.
- Stock snapshots load only for symbols EDMP already has in `staging.assets`. The loader
  never creates assets: an unknown symbol stops the load (`--macro-only` skips stocks).
- Stock snapshots are also rolled up to EDMP's ETFs (`etf.rollup`, `config/etf_map.json`)
  and load against the ETFs, which EDMP has. `--no-stocks` loads the Fed and ETF rows only.
- One transaction per call; rows are upserted on the full version key, so reloading the
  same run is a no-op and different model, prompt or rules versions sit side by side.

Requires the `postgres` extra (psycopg) and EDMP's schema plus `sql/001_agent_snapshots.sql`
(apply it with `--apply-schema`). ADR 0017.
"""

import argparse
import json
import os
import sys
from pathlib import Path

from . import etf as etf_rollup
from .prompts import PROMPT_VERSION
from .schemas import AgentSnapshot, MacroSnapshot

SQL_DIR = Path(__file__).resolve().parents[2] / "sql"

MACRO_SQL = """
INSERT INTO analytics.macro_sentiment_snapshots (
  symbol, as_of, window_hours, model, rules_version, prompt_version, schema_version,
  document_count, stance_balance, statement_presser_gap, guidance_certainty_mean,
  stance_change, replay_share, label_agreement_mean, snapshot)
VALUES (%(symbol)s, %(as_of)s, %(window_hours)s, %(model)s, %(rules_version)s,
        %(prompt_version)s, %(schema_version)s, %(document_count)s, %(stance_balance)s,
        %(statement_presser_gap)s, %(guidance_certainty_mean)s, %(stance_change)s,
        %(replay_share)s, %(label_agreement_mean)s, %(snapshot)s)
ON CONFLICT (symbol, as_of, window_hours, model, rules_version, prompt_version)
DO UPDATE SET snapshot = EXCLUDED.snapshot, loaded_at = now()
"""

STOCK_SQL = """
INSERT INTO analytics.agent_sentiment_snapshots (
  asset_id, as_of, window_hours, model, rules_version, prompt_version, schema_version,
  document_count, tone_mean, fact_perception_gap, management_tone_mean, qa_pressure_mean,
  retail_news_gap, off_target_news_share, replay_share, label_agreement_mean, sufficient,
  snapshot)
VALUES (%(asset_id)s, %(as_of)s, %(window_hours)s, %(model)s, %(rules_version)s,
        %(prompt_version)s, %(schema_version)s, %(document_count)s, %(tone_mean)s,
        %(fact_perception_gap)s, %(management_tone_mean)s, %(qa_pressure_mean)s,
        %(retail_news_gap)s, %(off_target_news_share)s, %(replay_share)s,
        %(label_agreement_mean)s, %(sufficient)s, %(snapshot)s)
ON CONFLICT (asset_id, as_of, window_hours, model, rules_version, prompt_version)
DO UPDATE SET snapshot = EXCLUDED.snapshot, loaded_at = now()
"""


def _prompt_version(folder: Path) -> str:
    """The prompt version a cutoff folder was measured with (from its measurements)."""
    for name in ("measurements.jsonl", "macro_measurements.jsonl"):
        path = folder / name
        if path.exists():
            for line in path.read_text().splitlines():
                if line.strip():
                    return json.loads(line)["prompt_version"]
    return PROMPT_VERSION


def read_runs(run_dir: Path):
    """Every snapshot under a run directory (one subfolder per cutoff), each with the
    prompt version it was measured with: [(AgentSnapshot, pv)], [(MacroSnapshot, pv)]."""
    stocks, macro = [], []
    for folder in sorted(p for p in run_dir.iterdir() if p.is_dir()):
        version = _prompt_version(folder)
        for name, schema, out in (("snapshots.jsonl", AgentSnapshot, stocks),
                                  ("macro_snapshots.jsonl", MacroSnapshot, macro)):
            path = folder / name
            if path.exists():
                out += [(schema.model_validate_json(line), version)
                        for line in path.read_text().splitlines() if line.strip()]
    return stocks, macro


def macro_row(snap: MacroSnapshot, prompt_version: str) -> dict:
    data = snap.model_dump(mode="json")
    return {k: data[k] for k in ("symbol", "as_of", "window_hours", "model", "rules_version",
                                  "schema_version", "document_count", "stance_balance",
                                  "statement_presser_gap", "guidance_certainty_mean",
                                  "stance_change", "replay_share", "label_agreement_mean")} | {
        "prompt_version": prompt_version, "snapshot": json.dumps(data, sort_keys=True)}


def stock_row(snap: AgentSnapshot, asset_id: int, prompt_version: str) -> dict:
    data = snap.model_dump(mode="json")
    fields = ("as_of", "window_hours", "model", "schema_version", "document_count", "tone_mean",
              "fact_perception_gap", "management_tone_mean", "qa_pressure_mean",
              "retail_news_gap", "off_target_news_share", "replay_share",
              "label_agreement_mean")
    return {k: data[k] for k in fields} | {
        "asset_id": asset_id, "rules_version": snap.coverage.rules_version,
        "prompt_version": prompt_version, "sufficient": snap.coverage.sufficient,
        "snapshot": json.dumps(data, sort_keys=True)}


EVENTS_SQL = """
INSERT INTO analytics.agent_event_features (
  asset_id, as_of, window_hours, taxonomy_version, events, new_events, accepted_events,
  claims, claims_supported, claims_contradicted, claims_not_found, claims_unverified,
  class_counts)
VALUES (%(asset_id)s, %(as_of)s, %(window_hours)s, %(taxonomy_version)s, %(events)s,
        %(new_events)s, %(accepted_events)s, %(claims)s, %(claims_supported)s,
        %(claims_contradicted)s, %(claims_not_found)s, %(claims_unverified)s, %(class_counts)s)
ON CONFLICT (asset_id, as_of, window_hours, taxonomy_version)
DO UPDATE SET events = EXCLUDED.events, new_events = EXCLUDED.new_events,
  accepted_events = EXCLUDED.accepted_events, claims = EXCLUDED.claims,
  claims_supported = EXCLUDED.claims_supported,
  claims_contradicted = EXCLUDED.claims_contradicted,
  claims_not_found = EXCLUDED.claims_not_found,
  claims_unverified = EXCLUDED.claims_unverified, class_counts = EXCLUDED.class_counts,
  loaded_at = now()
"""


ETF_SQL = """
INSERT INTO analytics.etf_sentiment_snapshots (
  asset_id, as_of, window_hours, model, rules_version, prompt_version, map_version,
  constituents, covered, coverage_share, document_count, tone_mean, fact_perception_gap,
  management_tone_mean, qa_pressure_mean, replay_share, covered_symbols)
VALUES (%(asset_id)s, %(as_of)s, %(window_hours)s, %(model)s, %(rules_version)s,
        %(prompt_version)s, %(map_version)s, %(constituents)s, %(covered)s,
        %(coverage_share)s, %(document_count)s, %(tone_mean)s, %(fact_perception_gap)s,
        %(management_tone_mean)s, %(qa_pressure_mean)s, %(replay_share)s, %(covered_symbols)s)
ON CONFLICT (asset_id, as_of, window_hours, model, rules_version, prompt_version, map_version)
DO UPDATE SET covered = EXCLUDED.covered, coverage_share = EXCLUDED.coverage_share,
  document_count = EXCLUDED.document_count, tone_mean = EXCLUDED.tone_mean,
  fact_perception_gap = EXCLUDED.fact_perception_gap,
  management_tone_mean = EXCLUDED.management_tone_mean,
  qa_pressure_mean = EXCLUDED.qa_pressure_mean, replay_share = EXCLUDED.replay_share,
  covered_symbols = EXCLUDED.covered_symbols, loaded_at = now()
"""


def read_events(run_dir: Path) -> tuple[list[dict], str | None]:
    """The agents' per-stock, per-cutoff features and the taxonomy version they used."""
    path = run_dir / "events" / "features.jsonl"
    rows = [json.loads(x) for x in path.read_text().splitlines() if x.strip()] \
        if path.exists() else []
    registry = run_dir / "events" / "registry.jsonl"
    version = None
    if registry.exists():
        lines = [json.loads(x) for x in registry.read_text().splitlines() if x.strip()]
        version = lines[-1]["taxonomy_version"] if lines else None
    return rows, version


def load(conn, stocks: list[tuple[AgentSnapshot, str]], macro: list[tuple[MacroSnapshot, str]],
         *, macro_only: bool = False, events: list[dict] | None = None,
         taxonomy_version: str | None = None, etfs: list[dict] | None = None,
         no_stocks: bool = False) -> dict[str, int]:
    """Load in one transaction. Raises ValueError, loading nothing, on unknown symbols.
    `etfs` are `etf.rollup` rows; `no_stocks` loads them and the Fed rows only."""
    events = [] if no_stocks else (events or [])
    stocks_in = [] if no_stocks else stocks
    etfs = [] if macro_only else (etfs or [])
    with conn.transaction(), conn.cursor() as cur:
        assets = {}
        if not macro_only and (stocks_in or events or etfs):
            symbols = sorted({snap.symbol for snap, _ in stocks_in} | {e["symbol"] for e in events}
                             | {e["symbol"] for e in etfs})
            cur.execute("SELECT symbol, asset_id FROM staging.assets WHERE symbol = ANY(%s)",
                        (symbols,))
            assets = dict(cur.fetchall())
            unknown = sorted(set(symbols) - set(assets))
            if unknown:
                raise ValueError(
                    f"symbols not in EDMP staging.assets: {', '.join(unknown)}. The loader "
                    "never creates assets: add them to EDMP's config/assets.csv and reload "
                    "EDMP, or pass --macro-only")
        for snap, version in macro:
            cur.execute(MACRO_SQL, macro_row(snap, version))
        if not macro_only:
            for row in etfs:
                cur.execute(ETF_SQL, row | {"asset_id": assets[row["symbol"]],
                                            "covered_symbols": json.dumps(row["covered_symbols"])})
            for snap, version in stocks_in:
                cur.execute(STOCK_SQL, stock_row(snap, assets[snap.symbol], version))
            for e in events:
                cur.execute(EVENTS_SQL, {k: e[k] for k in (
                    "as_of", "window_hours", "events", "new_events", "accepted_events", "claims",
                    "claims_supported", "claims_contradicted", "claims_not_found")} | {
                    "claims_unverified": e.get("claims_unverified", 0),
                    "asset_id": assets[e["symbol"]], "taxonomy_version": taxonomy_version or "?",
                    "class_counts": json.dumps(e["class_counts"], sort_keys=True)})
    return {"macro_snapshots": len(macro), "stock_snapshots": 0 if macro_only else len(stocks_in),
            "event_feature_rows": 0 if macro_only else len(events), "etf_rows": len(etfs)}


def pin(conn, model: str, rules_version: str, prompt_version: str, window_hours: int) -> None:
    """Set the one snapshot version the training view uses."""
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("DELETE FROM analytics.sentiment_feature_set")
        cur.execute("INSERT INTO analytics.sentiment_feature_set VALUES (true, %s, %s, %s, %s)",
                    (model, rules_version, prompt_version, window_hours))


def apply_schema(conn) -> None:
    for path in sorted(SQL_DIR.glob("*.sql")):
        conn.execute(path.read_text())


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Load sentiment snapshots into EDMP")
    parser.add_argument("--run-dir", type=Path, required=True,
                        help="A run's --out-dir (one subfolder per cutoff)")
    parser.add_argument("--dsn", default=os.environ.get("EDMP_DATABASE_URL", ""),
                        help="PostgreSQL connection string (default: EDMP_DATABASE_URL)")
    parser.add_argument("--macro-only", action="store_true",
                        help="Load only the Fed macro snapshots (no stock snapshots or "
                             "event features)")
    parser.add_argument("--no-stocks", action="store_true",
                        help="Load the Fed snapshots and the ETF rollup only (for an EDMP "
                             "without the stocks as assets)")
    parser.add_argument("--apply-schema", action="store_true",
                        help="Create the sentiment tables and the opt-in view first")
    parser.add_argument("--pin", action="store_true",
                        help="Pin the loaded version for the training view")
    args = parser.parse_args(argv)
    if not args.dsn:
        parser.error("give --dsn or set EDMP_DATABASE_URL")
    import psycopg  # optional dependency: pip install '.[postgres]'

    stocks, macro = read_runs(args.run_dir)
    with psycopg.connect(args.dsn) as conn:
        if args.apply_schema:
            apply_schema(conn)
        try:
            events, taxonomy_version = read_events(args.run_dir)
            counts = load(conn, stocks, macro, macro_only=args.macro_only, events=events,
                          taxonomy_version=taxonomy_version,
                          etfs=etf_rollup.rollup(stocks, etf_rollup.load_map()),
                          no_stocks=args.no_stocks)
        except ValueError as exc:
            parser.exit(2, f"market-sentiment-load-edmp: {exc}\n")
        if args.pin and (macro or stocks):
            first, version = (macro or stocks)[-1]  # the latest cutoff's version
            rules_version = getattr(first, "rules_version", None) or first.coverage.rules_version
            pin(conn, first.model, rules_version, version, first.window_hours)
    print(json.dumps(counts), file=sys.stdout)


if __name__ == "__main__":
    main()
