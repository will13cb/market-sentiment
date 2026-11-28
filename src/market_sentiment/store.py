"""Local SQLite store: LLM answer cache, Bedrock spend ledger, snapshot history.

One file holds all three, so a rerun is free and repeatable (cached answers), the
budget cap covers every run against the same store, and change-over-time reads earlier
snapshots without passing files around.
"""

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path

from .schemas import AgentSnapshot, MacroSnapshot

SCHEMA = """
CREATE TABLE IF NOT EXISTS llm_cache (
  key TEXT PRIMARY KEY,
  model TEXT NOT NULL,
  task TEXT NOT NULL,
  response TEXT NOT NULL,
  input_tokens INTEGER NOT NULL,
  output_tokens INTEGER NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS spend (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  model TEXT NOT NULL,
  task TEXT NOT NULL,
  input_tokens INTEGER NOT NULL,
  output_tokens INTEGER NOT NULL,
  usd REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
  symbol TEXT NOT NULL,
  as_of TEXT NOT NULL,
  window_hours INTEGER NOT NULL,
  model TEXT NOT NULL,
  rules_version TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  body TEXT NOT NULL,
  PRIMARY KEY (symbol, as_of, window_hours, model, rules_version, prompt_version)
);
CREATE TABLE IF NOT EXISTS macro_snapshots (
  symbol TEXT NOT NULL,
  as_of TEXT NOT NULL,
  window_hours INTEGER NOT NULL,
  model TEXT NOT NULL,
  rules_version TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  body TEXT NOT NULL,
  PRIMARY KEY (symbol, as_of, window_hours, model, rules_version, prompt_version)
);
"""


def _utc(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


class Store:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        with self._lock, self._db:
            self._db.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # --- LLM cache ----------------------------------------------------------------

    def cache_get(self, key: str) -> tuple[str, int, int] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT response, input_tokens, output_tokens FROM llm_cache WHERE key = ?", (key,)
            ).fetchone()
        return tuple(row) if row else None

    def cache_put(self, key, model, task, response, input_tokens, output_tokens) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO llm_cache VALUES (?, ?, ?, ?, ?, ?, ?)",
                (key, model, task, response, input_tokens, output_tokens, _utc(datetime.now(UTC))),
            )

    # --- Spend ledger -------------------------------------------------------------

    def spent_usd(self) -> float:
        with self._lock:
            (total,) = self._db.execute("SELECT COALESCE(SUM(usd), 0) FROM spend").fetchone()
        return float(total)

    def record_spend(self, model, task, input_tokens, output_tokens, usd) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO spend (at, model, task, input_tokens, output_tokens, usd) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (_utc(datetime.now(UTC)), model, task, input_tokens, output_tokens, usd),
            )

    # --- Snapshot history ---------------------------------------------------------

    def save_snapshot(self, snapshot: AgentSnapshot, prompt_version: str) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO snapshots VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    snapshot.symbol,
                    _utc(snapshot.as_of),
                    snapshot.window_hours,
                    snapshot.model,
                    snapshot.coverage.rules_version,
                    prompt_version,
                    snapshot.model_dump_json(),
                ),
            )

    def history(
        self, *, before: datetime, window_hours: int, model: str, rules_version: str,
        prompt_version: str,
    ) -> list[AgentSnapshot]:
        """Snapshots strictly before `before`, computed the same way (like for like)."""
        with self._lock:
            rows = self._db.execute(
                "SELECT body FROM snapshots WHERE as_of < ? AND window_hours = ? AND model = ? "
                "AND rules_version = ? AND prompt_version = ? ORDER BY symbol, as_of",
                (_utc(before), window_hours, model, rules_version, prompt_version),
            ).fetchall()
        return [AgentSnapshot.model_validate(json.loads(body)) for (body,) in rows]

    # --- Macro (Fed) snapshot history ---------------------------------------------

    def save_macro_snapshot(self, snapshot: MacroSnapshot, prompt_version: str) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO macro_snapshots VALUES (?, ?, ?, ?, ?, ?, ?)",
                (snapshot.symbol, _utc(snapshot.as_of), snapshot.window_hours, snapshot.model,
                 snapshot.rules_version, prompt_version, snapshot.model_dump_json()),
            )

    def macro_history(
        self, *, before: datetime, window_hours: int, model: str, rules_version: str,
        prompt_version: str,
    ) -> list[MacroSnapshot]:
        with self._lock:
            rows = self._db.execute(
                "SELECT body FROM macro_snapshots WHERE as_of < ? AND window_hours = ? "
                "AND model = ? AND rules_version = ? AND prompt_version = ? "
                "ORDER BY symbol, as_of",
                (_utc(before), window_hours, model, rules_version, prompt_version),
            ).fetchall()
        return [MacroSnapshot.model_validate(json.loads(body)) for (body,) in rows]
